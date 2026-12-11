from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as event_targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_event_sources as lambda_event_sources
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_sqs as sqs
from constructs import Construct

from shared_options import operator_policy_build_argument, operator_policy_environment

DEPLOY_DIRECTORY = Path(__file__).resolve().parent.parent
REPOSITORY_ROOT_DIRECTORY = DEPLOY_DIRECTORY.parent.parent
IMAGE_DOCKERFILE_PATH = "deploy/aws-cdk/event_driven_function/Dockerfile"
DEFAULT_TACTUS_REQUIREMENT = "tactus[aws-durable]>=0.55.0"
FUNCTION_ALIAS_NAME = "live"
INBOX_IDENTIFIER = "refund-desk"
DURABLE_EXECUTION_NAME = "refund-desk-main"
DURABLE_EXECUTION_TIMEOUT = Duration.days(365)
DURABLE_EXECUTION_RETENTION = Duration.days(14)
DURABLE_EXECUTION_POLICY_NAME = "service-role/AWSLambdaBasicDurableExecutionRolePolicy"
PROCEDURE_ACCEPTED_SOURCES = "email,heartbeat"
PROCEDURE_DEDUPE_FIELD_NAME = "id"
HEARTBEAT_SOURCE_NAME = "heartbeat"
HEARTBEAT_INTERVAL = Duration.minutes(5)
CUSTOM_EVENT_BUS_SOURCE_NAME = "tactus.demo"
FORWARDER_TIMEOUT = Duration.seconds(30)
SENDER_TIMEOUT = Duration.seconds(15)
QUEUE_VISIBILITY_TIMEOUT = Duration.seconds(180)
MAXIMUM_RECEIVE_COUNT_BEFORE_DEAD_LETTER = 5
TABLE_ACTIONS_FOR_INBOX_STORE = [
    "dynamodb:GetItem",
    "dynamodb:PutItem",
    "dynamodb:UpdateItem",
    "dynamodb:DeleteItem",
    "dynamodb:Query",
]


def context_flag_is_enabled(raw_value, default_value):
    if raw_value is None:
        return default_value
    return str(raw_value).lower() == "true"


class EventDrivenDeskStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **stack_options) -> None:
        super().__init__(scope, construct_id, **stack_options)

        tactus_requirement = (
            self.node.try_get_context("tactus_requirement") or DEFAULT_TACTUS_REQUIREMENT
        )
        inbound_queue_is_fifo = context_flag_is_enabled(
            self.node.try_get_context("fifo_inbound_queue"), False
        )
        outbound_queue_is_fifo = context_flag_is_enabled(
            self.node.try_get_context("fifo_outbound_queue"), False
        )
        heartbeat_is_enabled = context_flag_is_enabled(
            self.node.try_get_context("heartbeat_enabled"), True
        )

        self.inbox_table = dynamodb.Table(
            self,
            "InboxTable",
            partition_key=dynamodb.Attribute(name="inbox_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="record_key", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="expires_at",
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.inbound_dead_letter_queue = self.build_queue(
            "InboundDeadLetterQueue", inbound_queue_is_fifo
        )
        self.inbound_queue = self.build_queue(
            "InboundQueue",
            inbound_queue_is_fifo,
            dead_letter_queue=sqs.DeadLetterQueue(
                max_receive_count=MAXIMUM_RECEIVE_COUNT_BEFORE_DEAD_LETTER,
                queue=self.inbound_dead_letter_queue,
            ),
            content_based_deduplication=inbound_queue_is_fifo,
        )
        self.outbound_dead_letter_queue = self.build_queue(
            "OutboundDeadLetterQueue", outbound_queue_is_fifo
        )
        self.outbound_queue = self.build_queue(
            "OutboundQueue",
            outbound_queue_is_fifo,
            dead_letter_queue=sqs.DeadLetterQueue(
                max_receive_count=MAXIMUM_RECEIVE_COUNT_BEFORE_DEAD_LETTER,
                queue=self.outbound_dead_letter_queue,
            ),
        )

        reactive_image_code_arguments = {
            "platform": ecr_assets.Platform.LINUX_AMD64,
            "file": IMAGE_DOCKERFILE_PATH,
            "build_args": {"TACTUS_REQUIREMENT": tactus_requirement, **operator_policy_build_argument(self)},
        }

        reactive_function_environment = {
            "TACTUS_PROCEDURE_PATH": "reactive_refund_desk.tac",
            "TACTUS_REACTIVE_TABLE_NAME": self.inbox_table.table_name,
            "TACTUS_REACTIVE_INBOX_ID": INBOX_IDENTIFIER,
            "TACTUS_REACTIVE_OUTBOUND_QUEUE_URL": self.outbound_queue.queue_url,
            "TACTUS_REACTIVE_OUTBOUND_QUEUE_FIFO": "true" if outbound_queue_is_fifo else "false",
        }
        reactive_function_environment.update(operator_policy_environment(self))
        reactive_function_environment["DSPY_CACHEDIR"] = "/tmp/dspy_cache"
        openai_secret_id = self.node.try_get_context("openai_secret_id")
        if openai_secret_id:
            reactive_function_environment["TACTUS_MODEL_KEY_SECRET_ID"] = openai_secret_id

        self.reactive_function = lambda_.DockerImageFunction(
            self,
            "ReactiveProcedureFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(REPOSITORY_ROOT_DIRECTORY),
                cmd=["tactus.adapters.aws_durable.reactive_lambda_handler.handler"],
                **reactive_image_code_arguments,
            ),
            architecture=lambda_.Architecture.X86_64,
            memory_size=1024,
            timeout=Duration.minutes(5),
            durable_config=lambda_.DurableConfig(
                execution_timeout=DURABLE_EXECUTION_TIMEOUT,
                retention_period=DURABLE_EXECUTION_RETENTION,
            ),
            environment=reactive_function_environment,
            logging_format=lambda_.LoggingFormat.JSON,
            application_log_level_v2=lambda_.ApplicationLogLevel.INFO,
            log_group=self.build_log_group("ReactiveProcedureLogGroup"),
        )
        self.reactive_function.role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(DURABLE_EXECUTION_POLICY_NAME)
        )
        if openai_secret_id:
            secretsmanager.Secret.from_secret_name_v2(
                self, "OpenAiApiKeySecret", openai_secret_id
            ).grant_read(self.reactive_function)
        self.reactive_function.add_to_role_policy(self.inbox_table_policy_statement())
        self.outbound_queue.grant_send_messages(self.reactive_function)
        self.function_alias = lambda_.Alias(
            self,
            "ReactiveProcedureAlias",
            alias_name=FUNCTION_ALIAS_NAME,
            version=self.reactive_function.current_version,
        )

        self.forwarder_function = lambda_.DockerImageFunction(
            self,
            "EventForwarderFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(REPOSITORY_ROOT_DIRECTORY),
                cmd=["event_forwarder.handler"],
                **reactive_image_code_arguments,
            ),
            architecture=lambda_.Architecture.X86_64,
            memory_size=512,
            timeout=FORWARDER_TIMEOUT,
            environment={
                "TACTUS_REACTIVE_TABLE_NAME": self.inbox_table.table_name,
                "TACTUS_REACTIVE_INBOX_ID": INBOX_IDENTIFIER,
                "TACTUS_FORWARDER_ACCEPTED_SOURCES": PROCEDURE_ACCEPTED_SOURCES,
                "TACTUS_FORWARDER_DEDUPE_BY": PROCEDURE_DEDUPE_FIELD_NAME,
                "TACTUS_FORWARDER_HEARTBEAT_SOURCE": HEARTBEAT_SOURCE_NAME,
            },
            logging_format=lambda_.LoggingFormat.JSON,
            application_log_level_v2=lambda_.ApplicationLogLevel.INFO,
            log_group=self.build_log_group("EventForwarderLogGroup"),
        )
        self.forwarder_function.add_to_role_policy(self.inbox_table_policy_statement())
        self.forwarder_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["lambda:SendDurableExecutionCallbackSuccess"],
                resources=[
                    self.reactive_function.function_arn,
                    f"{self.reactive_function.function_arn}:*",
                ],
            )
        )
        self.forwarder_function.add_event_source(
            lambda_event_sources.SqsEventSource(
                self.inbound_queue, batch_size=10, report_batch_item_failures=True
            )
        )

        self.heartbeat_rule = events.Rule(
            self,
            "HeartbeatRule",
            description="Demo heartbeat that keeps the refund desk's silence rule quiet",
            schedule=events.Schedule.rate(HEARTBEAT_INTERVAL),
            enabled=heartbeat_is_enabled,
            targets=[event_targets.LambdaFunction(self.forwarder_function, retry_attempts=2)],
        )
        self.custom_event_rule = events.Rule(
            self,
            "CustomEventRule",
            description="Events put on the default bus with source tactus.demo",
            event_pattern=events.EventPattern(source=[CUSTOM_EVENT_BUS_SOURCE_NAME]),
            targets=[event_targets.LambdaFunction(self.forwarder_function, retry_attempts=2)],
        )

        self.sender_function = lambda_.Function(
            self,
            "OutboundSenderFunction",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="outbound_sender.handler",
            code=lambda_.Code.from_asset(str(DEPLOY_DIRECTORY / "outbound_sender")),
            timeout=SENDER_TIMEOUT,
            memory_size=256,
            log_group=self.build_log_group("OutboundSenderLogGroup"),
        )
        self.sender_function.add_event_source(
            lambda_event_sources.SqsEventSource(
                self.outbound_queue, batch_size=10, report_batch_item_failures=True
            )
        )

        CfnOutput(self, "FunctionName", value=self.reactive_function.function_name)
        CfnOutput(self, "FunctionQualifier", value=FUNCTION_ALIAS_NAME)
        CfnOutput(self, "DurableExecutionName", value=DURABLE_EXECUTION_NAME)
        CfnOutput(
            self,
            "StartExecutionCommand",
            value=(
                f"aws lambda invoke --function-name {self.reactive_function.function_name}"
                f":{FUNCTION_ALIAS_NAME} --invocation-type Event"
                f" --durable-execution-name {DURABLE_EXECUTION_NAME}"
                " --cli-binary-format raw-in-base64-out --payload '{}' start-response.json"
            ),
        )
        CfnOutput(self, "InboxTableName", value=self.inbox_table.table_name)
        CfnOutput(self, "InboxIdentifier", value=INBOX_IDENTIFIER)
        CfnOutput(self, "InboundQueueUrl", value=self.inbound_queue.queue_url)
        CfnOutput(self, "InboundQueueIsFifo", value="true" if inbound_queue_is_fifo else "false")
        CfnOutput(self, "OutboundQueueUrl", value=self.outbound_queue.queue_url)
        CfnOutput(self, "EventForwarderFunctionName", value=self.forwarder_function.function_name)
        CfnOutput(self, "OutboundSenderLogGroupName", value=self.sender_function.log_group.log_group_name)
        CfnOutput(self, "ReactiveFunctionLogGroupName", value=self.reactive_function.log_group.log_group_name)
        CfnOutput(self, "ForwarderLogGroupName", value=self.forwarder_function.log_group.log_group_name)
        CfnOutput(self, "CustomEventSourceName", value=CUSTOM_EVENT_BUS_SOURCE_NAME)

    def build_queue(self, construct_id, queue_is_fifo, **queue_options):
        return sqs.Queue(
            self,
            construct_id,
            fifo=queue_is_fifo or None,
            visibility_timeout=QUEUE_VISIBILITY_TIMEOUT,
            retention_period=Duration.days(14),
            removal_policy=RemovalPolicy.DESTROY,
            **{
                option_name: option_value
                for option_name, option_value in queue_options.items()
                if option_value is not None and option_value is not False
            },
        )

    def build_log_group(self, construct_id):
        return logs.LogGroup(
            self,
            construct_id,
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

    def inbox_table_policy_statement(self):
        return iam.PolicyStatement(
            actions=TABLE_ACTIONS_FOR_INBOX_STORE, resources=[self.inbox_table.table_arn]
        )
