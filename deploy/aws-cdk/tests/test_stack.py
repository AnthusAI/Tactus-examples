import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from durable_demo.stack import DurableLongRunningStack


@pytest.fixture(scope="module")
def template():
    app = cdk.App()
    stack = DurableLongRunningStack(app, "TestStack")
    return Template.from_stack(stack)


def test_procedure_function_is_a_durable_container_image_function(template):
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "PackageType": "Image",
            "DurableConfig": {"ExecutionTimeout": 172800, "RetentionPeriodInDays": 14},
        },
    )


def test_exactly_one_function_is_durable(template):
    durable_functions = [
        resource
        for resource in template.find_resources("AWS::Lambda::Function").values()
        if "DurableConfig" in resource["Properties"]
    ]
    assert len(durable_functions) == 1


def test_procedure_function_role_has_the_durable_execution_managed_policy(template):
    template.has_resource_properties(
        "AWS::IAM::Role",
        {
            "ManagedPolicyArns": Match.array_with(
                [
                    {
                        "Fn::Join": [
                            "",
                            [
                                "arn:",
                                {"Ref": "AWS::Partition"},
                                ":iam::aws:policy/service-role/AWSLambdaBasicDurableExecutionRolePolicy",
                            ],
                        ]
                    }
                ]
            )
        },
    )


def test_alias_named_live_gives_a_qualified_invocation_target(template):
    template.has_resource_properties("AWS::Lambda::Alias", {"Name": "live"})


def test_approval_forwarder_may_send_callback_success_only(template):
    template.has_resource_properties(
        "AWS::IAM::Policy",
        {
            "PolicyDocument": {
                "Statement": Match.array_with(
                    [
                        Match.object_like(
                            {
                                "Action": "lambda:SendDurableExecutionCallbackSuccess",
                                "Effect": "Allow",
                            }
                        )
                    ]
                )
            }
        },
    )
    serialized_template = str(template.to_json())
    assert "SendDurableExecutionCallbackFailure" not in serialized_template


def test_approval_endpoint_is_a_function_url_on_the_forwarder_that_knows_the_user_pool_client(template):
    template.resource_count_is("AWS::Lambda::Url", 1)
    template.has_resource_properties("AWS::Lambda::Url", {"AuthType": "NONE"})
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Handler": "approval_forwarder.handler",
            "Runtime": "python3.13",
            "Environment": {
                "Variables": {
                    "COGNITO_CLIENT_ID": Match.any_value(),
                    "COGNITO_REGION": Match.any_value(),
                }
            },
        },
    )
    template.resource_count_is("AWS::SecretsManager::Secret", 0)


def test_people_sign_in_through_an_invitation_only_user_pool(template):
    template.resource_count_is("AWS::Cognito::UserPool", 1)
    template.has_resource_properties(
        "AWS::Cognito::UserPool",
        {"AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True}},
    )
    template.has_resource_properties(
        "AWS::Cognito::UserPoolClient",
        {"GenerateSecret": False, "ExplicitAuthFlows": Match.array_with(["ALLOW_USER_PASSWORD_AUTH"])},
    )


def test_stack_outputs_match_the_documented_names(template):
    outputs = template.to_json()["Outputs"]
    assert set(outputs) == {
        "FunctionName",
        "FunctionQualifier",
        "ApprovalEndpointUrl",
        "ApproverUserPoolId",
        "ApproverClientId",
    }
    assert outputs["FunctionQualifier"]["Value"] == "live"


def test_requirement_context_reaches_the_image_build_arguments(tmp_path):
    app = cdk.App(
        context={"tactus_requirement": "tactus[aws-durable]==9.9.9"}, outdir=str(tmp_path)
    )
    DurableLongRunningStack(app, "ContextStack")
    app.synth()
    asset_manifest = json.loads((tmp_path / "ContextStack.assets.json").read_text())
    build_arguments = [
        asset["source"].get("dockerBuildArgs") for asset in asset_manifest["dockerImages"].values()
    ]
    assert {"TACTUS_REQUIREMENT": "tactus[aws-durable]==9.9.9"} in build_arguments


def test_pending_requests_live_in_a_pay_per_request_table_with_expiry(template):
    template.has_resource_properties(
        "AWS::DynamoDB::Table",
        {
            "BillingMode": "PAY_PER_REQUEST",
            "KeySchema": [{"AttributeName": "callback_id", "KeyType": "HASH"}],
            "TimeToLiveSpecification": {"AttributeName": "expires_at_ttl", "Enabled": True},
        },
    )


def test_both_functions_know_the_approval_table(template):
    functions = template.find_resources("AWS::Lambda::Function")
    with_table = [
        resource
        for resource in functions.values()
        if "APPROVAL_TABLE_NAME" in resource["Properties"].get("Environment", {}).get("Variables", {})
    ]
    assert len(with_table) == 2
