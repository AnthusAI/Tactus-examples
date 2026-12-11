from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

from shared_options import operator_policy_build_argument, operator_policy_environment

DEPLOY_DIRECTORY = Path(__file__).resolve().parent.parent
DEFAULT_TACTUS_REQUIREMENT = "tactus[aws-durable]>=0.55.0"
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

        procedure_environment = dict(operator_policy_environment(self))
        procedure_environment["DSPY_CACHEDIR"] = "/tmp/dspy_cache"
        if openai_secret_id:
            procedure_environment["TACTUS_MODEL_KEY_SECRET_ID"] = openai_secret_id

        self.approval_table = dynamodb.Table(
            self,
            "ApprovalRequests",
            partition_key=dynamodb.Attribute(
                name="callback_id", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="expires_at_ttl",
            removal_policy=RemovalPolicy.DESTROY,
        )
        procedure_environment["APPROVAL_TABLE_NAME"] = self.approval_table.table_name

        self.procedure_function = lambda_.DockerImageFunction(
            self,
            "DurableProcedureFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(DEPLOY_DIRECTORY / "function"),
                platform=ecr_assets.Platform.LINUX_AMD64,
                build_args={"TACTUS_REQUIREMENT": tactus_requirement, **operator_policy_build_argument(self)},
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
        if openai_secret_id:
            secretsmanager.Secret.from_secret_name_v2(
                self, "OpenAiApiKeySecret", openai_secret_id
            ).grant_read(self.procedure_function)
        self.procedure_function.role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(DURABLE_EXECUTION_POLICY_NAME)
        )
        self.approval_table.grant_write_data(self.procedure_function)
        self.function_alias = lambda_.Alias(
            self,
            "DurableProcedureAlias",
            alias_name=FUNCTION_ALIAS_NAME,
            version=self.procedure_function.current_version,
        )

        self.approver_pool = cognito.UserPool(
            self,
            "ApproverPool",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(username=True, email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            password_policy=cognito.PasswordPolicy(min_length=12),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            removal_policy=RemovalPolicy.DESTROY,
        )
        self.approver_client = self.approver_pool.add_client(
            "ApproverClient",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(user_password=True),
            access_token_validity=Duration.hours(1),
            prevent_user_existence_errors=True,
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
                "COGNITO_REGION": self.region,
                "COGNITO_CLIENT_ID": self.approver_client.user_pool_client_id,
                "APPROVAL_TABLE_NAME": self.approval_table.table_name,
            },
            log_group=logs.LogGroup(
                self,
                "ApprovalForwarderLogGroup",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        self.approval_table.grant_read_write_data(self.approval_forwarder_function)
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

        CfnOutput(self, "FunctionName", value=self.procedure_function.function_name)
        CfnOutput(self, "FunctionQualifier", value=FUNCTION_ALIAS_NAME)
        CfnOutput(self, "ApprovalEndpointUrl", value=approval_function_url.url.rstrip("/"))
        CfnOutput(self, "ApproverUserPoolId", value=self.approver_pool.user_pool_id)
        CfnOutput(self, "ApproverClientId", value=self.approver_client.user_pool_client_id)
