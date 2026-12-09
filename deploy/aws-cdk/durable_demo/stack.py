from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_logs_destinations as logs_destinations
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

DEPLOY_DIRECTORY = Path(__file__).resolve().parent.parent
DEFAULT_TACTUS_REQUIREMENT = "tactus[aws-durable]"
FUNCTION_ALIAS_NAME = "live"
DURABLE_EXECUTION_TIMEOUT = Duration.days(2)
DURABLE_EXECUTION_RETENTION = Duration.days(14)
DURABLE_EXECUTION_POLICY_NAME = "service-role/AWSLambdaBasicDurableExecutionRolePolicy"


class DurableLongRunningStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **stack_options) -> None:
        super().__init__(scope, construct_id, **stack_options)

        tactus_requirement = (
            self.node.try_get_context("tactus_requirement") or DEFAULT_TACTUS_REQUIREMENT
        )
        openai_secret_id = self.node.try_get_context("openai_secret_id")

        procedure_environment = {}
        if openai_secret_id:
            procedure_environment["OPENAI_API_KEY"] = secretsmanager.Secret.from_secret_name_v2(
                self, "OpenAiApiKeySecret", openai_secret_id
            ).secret_value.unsafe_unwrap()

        self.procedure_function = lambda_.DockerImageFunction(
            self,
            "DurableProcedureFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(DEPLOY_DIRECTORY / "function"),
                platform=ecr_assets.Platform.LINUX_AMD64,
                build_args={"TACTUS_REQUIREMENT": tactus_requirement},
            ),
            architecture=lambda_.Architecture.X86_64,
            memory_size=1024,
            timeout=Duration.minutes(5),
            durable_config=lambda_.DurableConfig(
                execution_timeout=DURABLE_EXECUTION_TIMEOUT,
                retention_period=DURABLE_EXECUTION_RETENTION,
            ),
            environment=procedure_environment,
            logging_format=lambda_.LoggingFormat.JSON,
            application_log_level_v2=lambda_.ApplicationLogLevel.INFO,
            log_group=logs.LogGroup(
                self,
                "DurableProcedureLogGroup",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        self.procedure_function.role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(DURABLE_EXECUTION_POLICY_NAME)
        )
        self.function_alias = lambda_.Alias(
            self,
            "DurableProcedureAlias",
            alias_name=FUNCTION_ALIAS_NAME,
            version=self.procedure_function.current_version,
        )

        self.approval_token_secret = secretsmanager.Secret(
            self,
            "ApprovalToken",
            description="Bearer token required by the Tactus approval endpoint",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                exclude_punctuation=True, password_length=40
            ),
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.approval_forwarder_function = lambda_.Function(
            self,
            "ApprovalForwarderFunction",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="approval_forwarder.handler",
            code=lambda_.Code.from_asset(str(DEPLOY_DIRECTORY / "approval_endpoint")),
            timeout=Duration.seconds(15),
            memory_size=256,
            environment={
                "APPROVAL_TOKEN_SECRET_ARN": self.approval_token_secret.secret_arn,
            },
            log_group=logs.LogGroup(
                self,
                "ApprovalForwarderLogGroup",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        self.approval_token_secret.grant_read(self.approval_forwarder_function)
        self.approval_forwarder_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["lambda:SendDurableExecutionCallbackSuccess"],
                resources=[
                    self.procedure_function.function_arn,
                    f"{self.procedure_function.function_arn}:*",
                ],
            )
        )
        approval_function_url = self.approval_forwarder_function.add_function_url(
            auth_type=lambda_.FunctionUrlAuthType.NONE
        )

        self.pending_approvals_table = dynamodb.Table(
            self,
            "PendingApprovalsTable",
            partition_key=dynamodb.Attribute(name="callback_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.approval_recorder_function = lambda_.Function(
            self,
            "ApprovalRecorderFunction",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="approval_recorder.handler",
            code=lambda_.Code.from_asset(str(DEPLOY_DIRECTORY / "approval_recorder")),
            timeout=Duration.seconds(15),
            memory_size=256,
            environment={"PENDING_APPROVALS_TABLE_NAME": self.pending_approvals_table.table_name},
        )
        self.pending_approvals_table.grant_write_data(self.approval_recorder_function)
        self.procedure_function.log_group.add_subscription_filter(
            "ApprovalRequestedSubscription",
            destination=logs_destinations.LambdaDestination(self.approval_recorder_function),
            filter_pattern=logs.FilterPattern.literal('"Durable approval requested"'),
        )

        self.approval_host_function = lambda_.Function(
            self,
            "ApprovalHostFunction",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="approval_host.handler",
            code=lambda_.Code.from_asset(str(DEPLOY_DIRECTORY / "approval_host")),
            timeout=Duration.seconds(15),
            memory_size=256,
            environment={
                "PENDING_APPROVALS_TABLE_NAME": self.pending_approvals_table.table_name,
                "APPROVAL_TOKEN_SECRET_ARN": self.approval_token_secret.secret_arn,
            },
            log_group=logs.LogGroup(
                self,
                "ApprovalHostLogGroup",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        self.pending_approvals_table.grant_read_write_data(self.approval_host_function)
        self.approval_token_secret.grant_read(self.approval_host_function)
        self.approval_host_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["lambda:SendDurableExecutionCallbackSuccess"],
                resources=[
                    self.procedure_function.function_arn,
                    f"{self.procedure_function.function_arn}:*",
                ],
            )
        )
        approval_host_url = self.approval_host_function.add_function_url(
            auth_type=lambda_.FunctionUrlAuthType.NONE
        )

        CfnOutput(self, "FunctionName", value=self.procedure_function.function_name)
        CfnOutput(self, "FunctionQualifier", value=FUNCTION_ALIAS_NAME)
        CfnOutput(self, "ApprovalEndpointUrl", value=approval_function_url.url.rstrip("/"))
        CfnOutput(self, "ApprovalTokenSecretArn", value=self.approval_token_secret.secret_arn)
        CfnOutput(self, "ApprovalHostUrl", value=approval_host_url.url)
