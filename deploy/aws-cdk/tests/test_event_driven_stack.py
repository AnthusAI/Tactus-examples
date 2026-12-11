import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from event_driven_demo.stack import EventDrivenDeskStack


def synthesize_template(context=None):
    app = cdk.App(context=context or {})
    return Template.from_stack(EventDrivenDeskStack(app, "TestEventDrivenStack"))


@pytest.fixture(scope="module")
def template():
    return synthesize_template()


def find_function_by_handler_or_command(template, expected_command_or_handler):
    matching_functions = [
        resource["Properties"]
        for resource in template.find_resources("AWS::Lambda::Function").values()
        if expected_command_or_handler
        in (
            [resource["Properties"].get("Handler")]
            + (resource["Properties"].get("ImageConfig", {}).get("Command") or [])
        )
    ]
    assert len(matching_functions) == 1
    return matching_functions[0]


def all_policy_statements(template):
    statements = []
    for policy in template.find_resources("AWS::IAM::Policy").values():
        raw_statements = policy["Properties"]["PolicyDocument"]["Statement"]
        statements.extend(raw_statements)
    return statements


def actions_of(statement):
    actions = statement["Action"]
    return actions if isinstance(actions, list) else [actions]


def test_reactive_function_is_the_only_durable_function_and_uses_the_reactive_handler(template):
    durable_functions = [
        resource["Properties"]
        for resource in template.find_resources("AWS::Lambda::Function").values()
        if "DurableConfig" in resource["Properties"]
    ]
    assert len(durable_functions) == 1
    reactive_function = durable_functions[0]
    assert reactive_function["PackageType"] == "Image"
    assert reactive_function["DurableConfig"] == {
        "ExecutionTimeout": 365 * 24 * 3600,
        "RetentionPeriodInDays": 14,
    }
    assert reactive_function["ImageConfig"]["Command"] == [
        "tactus.adapters.aws_durable.reactive_lambda_handler.handler"
    ]


def test_reactive_function_environment_names_every_adapter_variable(template):
    reactive_function = find_function_by_handler_or_command(
        template, "tactus.adapters.aws_durable.reactive_lambda_handler.handler"
    )
    environment = reactive_function["Environment"]["Variables"]
    assert environment["TACTUS_PROCEDURE_PATH"] == "reactive_refund_desk.tac"
    assert environment["TACTUS_REACTIVE_INBOX_ID"] == "refund-desk"
    assert environment["TACTUS_REACTIVE_OUTBOUND_QUEUE_FIFO"] == "false"
    assert environment["TACTUS_REACTIVE_TABLE_NAME"]["Ref"].startswith("InboxTable")
    assert environment["TACTUS_REACTIVE_OUTBOUND_QUEUE_URL"]["Ref"].startswith("OutboundQueue")


def test_reactive_function_role_has_the_durable_execution_managed_policy(template):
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


def test_alias_named_live_points_at_the_reactive_function(template):
    template.resource_count_is("AWS::Lambda::Alias", 1)
    template.has_resource_properties("AWS::Lambda::Alias", {"Name": "live"})


def test_table_has_the_keys_ttl_and_on_demand_billing_the_adapter_expects(template):
    template.has_resource_properties(
        "AWS::DynamoDB::Table",
        {
            "KeySchema": [
                {"AttributeName": "inbox_id", "KeyType": "HASH"},
                {"AttributeName": "record_key", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": Match.array_with(
                [
                    {"AttributeName": "inbox_id", "AttributeType": "S"},
                    {"AttributeName": "record_key", "AttributeType": "S"},
                ]
            ),
            "BillingMode": "PAY_PER_REQUEST",
            "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
        },
    )
    template.resource_count_is("AWS::DynamoDB::Table", 1)


def test_queues_are_standard_by_default_with_dead_letter_queues(template):
    template.resource_count_is("AWS::SQS::Queue", 4)
    for queue in template.find_resources("AWS::SQS::Queue").values():
        assert "FifoQueue" not in queue["Properties"]
    template.has_resource_properties(
        "AWS::SQS::Queue",
        {"RedrivePolicy": {"deadLetterTargetArn": Match.any_value(), "maxReceiveCount": 5}},
    )


def test_fifo_context_options_make_the_matching_queues_fifo():
    fifo_template = synthesize_template(
        {"fifo_inbound_queue": "true", "fifo_outbound_queue": "true"}
    )
    for queue in fifo_template.find_resources("AWS::SQS::Queue").values():
        assert queue["Properties"]["FifoQueue"] is True
    fifo_template.has_resource_properties(
        "AWS::SQS::Queue", {"FifoQueue": True, "ContentBasedDeduplication": True}
    )
    reactive_function = find_function_by_handler_or_command(
        fifo_template, "tactus.adapters.aws_durable.reactive_lambda_handler.handler"
    )
    assert (
        reactive_function["Environment"]["Variables"]["TACTUS_REACTIVE_OUTBOUND_QUEUE_FIFO"]
        == "true"
    )


def test_only_the_outbound_queue_is_fifo_when_only_that_option_is_set():
    mixed_template = synthesize_template({"fifo_outbound_queue": "true"})
    fifo_flags = [
        queue["Properties"].get("FifoQueue", False)
        for queue in mixed_template.find_resources("AWS::SQS::Queue").values()
    ]
    assert sorted(fifo_flags) == [False, False, True, True]


def test_one_forwarder_is_triggered_by_the_inbound_queue_with_partial_batch_responses(template):
    template.has_resource_properties(
        "AWS::Lambda::EventSourceMapping",
        {
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
            "EventSourceArn": {"Fn::GetAtt": [Match.string_like_regexp("InboundQueue.*"), "Arn"]},
            "FunctionName": {"Ref": Match.string_like_regexp("EventForwarderFunction.*")},
        },
    )


def test_both_event_bridge_rules_target_the_same_single_forwarder(template):
    template.resource_count_is("AWS::Events::Rule", 2)
    for rule in template.find_resources("AWS::Events::Rule").values():
        targets = rule["Properties"]["Targets"]
        assert len(targets) == 1
        assert targets[0]["Arn"]["Fn::GetAtt"][0].startswith("EventForwarderFunction")
    template.has_resource_properties(
        "AWS::Events::Rule", {"ScheduleExpression": "rate(5 minutes)", "State": "ENABLED"}
    )
    template.has_resource_properties(
        "AWS::Events::Rule", {"EventPattern": {"source": ["tactus.demo"]}}
    )


def test_heartbeat_can_be_disabled_with_context():
    quiet_template = synthesize_template({"heartbeat_enabled": "false"})
    quiet_template.has_resource_properties(
        "AWS::Events::Rule", {"ScheduleExpression": "rate(5 minutes)", "State": "DISABLED"}
    )


def test_forwarder_may_complete_callbacks_and_use_the_table_but_not_fail_callbacks(template):
    statements = all_policy_statements(template)
    callback_statements = [
        statement
        for statement in statements
        if "lambda:SendDurableExecutionCallbackSuccess" in actions_of(statement)
    ]
    assert len(callback_statements) == 1
    assert actions_of(callback_statements[0]) == ["lambda:SendDurableExecutionCallbackSuccess"]
    assert "SendDurableExecutionCallbackFailure" not in json.dumps(template.to_json())
    table_statements = [
        statement for statement in statements if "dynamodb:PutItem" in actions_of(statement)
    ]
    assert len(table_statements) == 2
    for table_statement in table_statements:
        assert sorted(actions_of(table_statement)) == [
            "dynamodb:DeleteItem",
            "dynamodb:GetItem",
            "dynamodb:PutItem",
            "dynamodb:Query",
            "dynamodb:UpdateItem",
        ]


def test_reactive_function_may_send_to_the_outbound_queue_only(template):
    send_statements = [
        statement for statement in all_policy_statements(template) if "sqs:SendMessage" in actions_of(statement)
    ]
    assert len(send_statements) == 1
    queue_logical_name = send_statements[0]["Resource"]["Fn::GetAtt"][0]
    assert queue_logical_name.startswith("OutboundQueue")
    assert "DeadLetter" not in queue_logical_name


def test_sender_is_a_plain_python_function_without_credentials(template):
    sender = find_function_by_handler_or_command(template, "outbound_sender.handler")
    assert sender["Runtime"] == "python3.13"
    assert "Environment" not in sender
    template.has_resource_properties(
        "AWS::Lambda::EventSourceMapping",
        {
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
            "EventSourceArn": {"Fn::GetAtt": [Match.string_like_regexp("OutboundQueue.*"), "Arn"]},
        },
    )


def test_forwarder_environment_matches_the_procedure_inbox_declaration(template):
    forwarder = find_function_by_handler_or_command(template, "event_forwarder.handler")
    environment = forwarder["Environment"]["Variables"]
    assert environment["TACTUS_FORWARDER_ACCEPTED_SOURCES"] == "email,heartbeat"
    assert environment["TACTUS_FORWARDER_DEDUPE_BY"] == "id"
    assert environment["TACTUS_REACTIVE_INBOX_ID"] == "refund-desk"
    assert "DurableConfig" not in forwarder


def test_stack_outputs_match_the_documented_names(template):
    outputs = template.to_json()["Outputs"]
    assert set(outputs) == {
        "FunctionName",
        "FunctionQualifier",
        "DurableExecutionName",
        "StartExecutionCommand",
        "InboxTableName",
        "InboxIdentifier",
        "InboundQueueUrl",
        "InboundQueueIsFifo",
        "OutboundQueueUrl",
        "EventForwarderFunctionName",
        "OutboundSenderLogGroupName",
        "ReactiveFunctionLogGroupName",
        "ForwarderLogGroupName",
        "CustomEventSourceName",
    }
    assert outputs["FunctionQualifier"]["Value"] == "live"
    assert outputs["DurableExecutionName"]["Value"] == "refund-desk-main"
    start_command = json.dumps(outputs["StartExecutionCommand"]["Value"])
    assert "--durable-execution-name refund-desk-main" in start_command
    assert "--invocation-type Event" in start_command


def test_both_lambda_images_are_built_from_one_asset_with_the_requirement_argument(tmp_path):
    app = cdk.App(
        context={"tactus_requirement": "tactus[aws-durable]==9.9.9"}, outdir=str(tmp_path)
    )
    EventDrivenDeskStack(app, "ContextStack")
    app.synth()
    asset_manifest = json.loads((tmp_path / "ContextStack.assets.json").read_text())
    docker_images = list(asset_manifest["dockerImages"].values())
    assert len(docker_images) == 1
    assert docker_images[0]["source"]["dockerBuildArgs"] == {
        "TACTUS_REQUIREMENT": "tactus[aws-durable]==9.9.9"
    }
    assert docker_images[0]["source"]["dockerFile"] == "deploy/aws-cdk/event_driven_function/Dockerfile"


def test_image_build_context_contains_only_the_procedure_and_forwarder_sources(tmp_path):
    app = cdk.App(outdir=str(tmp_path))
    EventDrivenDeskStack(app, "ContextStack")
    app.synth()
    asset_manifest = json.loads((tmp_path / "ContextStack.assets.json").read_text())
    staged_directory_name = next(iter(asset_manifest["dockerImages"].values()))["source"]["directory"]
    staged_files = sorted(
        str(path.relative_to(tmp_path / staged_directory_name))
        for path in (tmp_path / staged_directory_name).rglob("*")
        if path.is_file()
    )
    assert staged_files == [
        ".dockerignore",
        "08-reactive-agents/01-short-run-support-agent.tac",
        "09-reactive-procedures/01-reactive-refund-desk.tac",
        "deploy/aws-cdk/event_driven_function/Dockerfile",
        "deploy/aws-cdk/event_forwarder/event_forwarder.py",
        "deploy/aws-cdk/event_forwarder/event_mapping.py",
        "deploy/aws-cdk/short_run_function/Dockerfile",
    ]


def test_openai_secret_context_puts_the_key_into_the_reactive_function_environment_only():
    template_with_secret = synthesize_template({"openai_secret_id": "acc-dogfood/openai"})
    functions = template_with_secret.find_resources("AWS::Lambda::Function")
    reactive_environments = [
        function["Properties"]["Environment"]["Variables"]
        for function in functions.values()
        if "TACTUS_PROCEDURE_PATH" in function["Properties"].get("Environment", {}).get("Variables", {})
    ]
    assert len(reactive_environments) == 1
    assert reactive_environments[0]["TACTUS_MODEL_KEY_SECRET_ID"] == "acc-dogfood/openai"
    assert "OPENAI_API_KEY" not in reactive_environments[0]
    assert "secretsmanager:GetSecretValue" in json.dumps(template_with_secret.to_json())


def test_reactive_function_has_no_openai_key_without_the_secret_context(template):
    functions = template.find_resources("AWS::Lambda::Function")
    for function in functions.values():
        variables = function["Properties"].get("Environment", {}).get("Variables", {})
        assert "OPENAI_API_KEY" not in variables
