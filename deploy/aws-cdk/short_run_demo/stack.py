import json
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_event_sources as lambda_event_sources
from aws_cdk import aws_logs as logs
from aws_cdk import aws_scheduler as scheduler
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_sqs as sqs
from constructs import Construct

DEPLOY_DIRECTORY = Path(__file__).resolve().parent.parent
REPOSITORY_ROOT_DIRECTORY = DEPLOY_DIRECTORY.parent.parent
IMAGE_DOCKERFILE_PATH = "deploy/aws-cdk/short_run_function/Dockerfile"
DEFAULT_TACTUS_REQUIREMENT = "tactus[aws]"
SESSION_IDENTIFIER = "support-desk"
FUNCTION_TIMEOUT = Duration.minutes(5)
QUEUE_VISIBILITY_TIMEOUT = Duration.minutes(30)
MAXIMUM_RECEIVE_COUNT_BEFORE_DEAD_LETTER = 3
TICK_INTERVAL = Duration.minutes(1)
TABLE_ACTIONS_FOR_SESSION_STORE = [
    "dynamodb:GetItem",
    "dynamodb:PutItem",
    "dynamodb:DeleteItem",
]


class ShortRunDeskStack(Stack):
    """The support agent from 08-reactive-agents, run as short runs on plain Lambda."""

    def __init__(self, scope: Construct, construct_id: str, **stack_options) -> None:
        super().__init__(scope, construct_id, **stack_options)

        tactus_requirement = (
            self.node.try_get_context("tactus_requirement") or DEFAULT_TACTUS_REQUIREMENT
        )
        openai_secret_id = self.node.try_get_context("openai_secret_id")
        ticks_are_enabled = str(self.node.try_get_context("ticks_enabled") or "true").lower() == "true"

        self.session_table = dynamodb.Table(
            self,
            "SessionTable",
            partition_key=dynamodb.Attribute(name="inbox_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="record_key", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.dead_letter_queue = sqs.Queue(
            self,
            "EventDeadLetterQueue",
            fifo=True,
            retention_period=Duration.days(14),
            removal_policy=RemovalPolicy.DESTROY,
        )
        self.event_queue = sqs.Queue(
            self,
            "EventQueue",
            fifo=True,
            visibility_timeout=QUEUE_VISIBILITY_TIMEOUT,
            retention_period=Duration.days(14),
            removal_policy=RemovalPolicy.DESTROY,
            dead_letter_queue=sqs.DeadLetterQueue(
                max_receive_count=MAXIMUM_RECEIVE_COUNT_BEFORE_DEAD_LETTER,
                queue=self.dead_letter_queue,
            ),
        )

        function_environment = {
            "TACTUS_PROCEDURE_PATH": "short_run_support_agent.tac",
            "TACTUS_SESSION_TABLE": self.session_table.table_name,
        }
        if openai_secret_id:
            function_environment["OPENAI_API_KEY"] = secretsmanager.Secret.from_secret_name_v2(
                self, "OpenAiApiKeySecret", openai_secret_id
            ).secret_value.unsafe_unwrap()

        self.short_run_function = lambda_.DockerImageFunction(
            self,
            "ShortRunFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(REPOSITORY_ROOT_DIRECTORY),
                cmd=["tactus.session.lambda_handler.handler"],
                platform=ecr_assets.Platform.LINUX_AMD64,
                file=IMAGE_DOCKERFILE_PATH,
                build_args={"TACTUS_REQUIREMENT": tactus_requirement},
            ),
            architecture=lambda_.Architecture.X86_64,
            memory_size=1024,
            timeout=FUNCTION_TIMEOUT,
            environment=function_environment,
            logging_format=lambda_.LoggingFormat.JSON,
            application_log_level_v2=lambda_.ApplicationLogLevel.INFO,
            log_group=logs.LogGroup(
                self,
                "ShortRunFunctionLogGroup",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        self.short_run_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=TABLE_ACTIONS_FOR_SESSION_STORE, resources=[self.session_table.table_arn]
            )
        )
        self.short_run_function.add_event_source(
            lambda_event_sources.SqsEventSource(
                self.event_queue, batch_size=1, report_batch_item_failures=True
            )
        )

        self.scheduler_role = iam.Role(
            self, "TickSchedulerRole", assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com")
        )
        self.event_queue.grant_send_messages(self.scheduler_role)
        self.tick_schedule = scheduler.CfnSchedule(
            self,
            "TickSchedule",
            description="The clock tick that lets the agent notice silence",
            flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
            schedule_expression=f"rate({int(TICK_INTERVAL.to_minutes())} minute)",
            state="ENABLED" if ticks_are_enabled else "DISABLED",
            target=scheduler.CfnSchedule.TargetProperty(
                arn=self.event_queue.queue_arn,
                role_arn=self.scheduler_role.role_arn,
                input=json.dumps({"session_id": SESSION_IDENTIFIER, "input": {"kind": "tick"}}),
                sqs_parameters=scheduler.CfnSchedule.SqsParametersProperty(
                    message_group_id=SESSION_IDENTIFIER
                ),
            ),
        )

        CfnOutput(self, "FunctionName", value=self.short_run_function.function_name)
        CfnOutput(self, "SessionTableName", value=self.session_table.table_name)
        CfnOutput(self, "SessionIdentifier", value=SESSION_IDENTIFIER)
        CfnOutput(self, "EventQueueUrl", value=self.event_queue.queue_url)
        CfnOutput(self, "DeadLetterQueueUrl", value=self.dead_letter_queue.queue_url)
        CfnOutput(self, "FunctionLogGroupName", value=self.short_run_function.log_group.log_group_name)
