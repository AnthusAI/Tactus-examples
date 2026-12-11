import hashlib
import json
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from short_run_demo.stack import ShortRunDeskStack

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CHAPTER_PROCEDURE_PATH = REPOSITORY_ROOT / "08-reactive-agents" / "01-short-run-support-agent.tac"
SHA256_OF_TACTUS_EXAMPLE_87 = "5b823378b16389ff9aa6ed95034e13a8e3a1195cea197e56f02848de979759fc"


@pytest.fixture(scope="module")
def template():
    return Template.from_stack(ShortRunDeskStack(cdk.App(), "TestShortRunStack"))


def test_chapter_copy_is_byte_identical_to_the_pinned_tactus_example():
    assert hashlib.sha256(CHAPTER_PROCEDURE_PATH.read_bytes()).hexdigest() == SHA256_OF_TACTUS_EXAMPLE_87, (
        "The copy of examples/87-short-run-support-agent.tac changed. Copy the file again from "
        "the Tactus repository and update the pinned digest in this test."
    )


def test_the_function_is_an_ordinary_lambda_not_a_durable_function(template):
    functions = [
        resource["Properties"]
        for resource in template.find_resources("AWS::Lambda::Function").values()
        if resource["Properties"].get("PackageType") == "Image"
    ]
    assert len(functions) == 1
    short_run_function = functions[0]
    assert "DurableConfig" not in short_run_function
    assert short_run_function["ImageConfig"]["Command"] == ["tactus.session.lambda_handler.handler"]
    assert short_run_function["Environment"]["Variables"]["TACTUS_PROCEDURE_PATH"] == "short_run_support_agent.tac"


def test_events_arrive_on_a_fifo_queue_with_a_dead_letter_queue_and_one_message_per_run(template):
    template.has_resource_properties(
        "AWS::SQS::Queue",
        {"FifoQueue": True, "RedrivePolicy": Match.object_like({"maxReceiveCount": 3})},
    )
    template.has_resource_properties(
        "AWS::Lambda::EventSourceMapping",
        {"BatchSize": 1, "FunctionResponseTypes": ["ReportBatchItemFailures"]},
    )


def test_the_event_queue_accepts_scheduler_messages_that_carry_no_deduplication_id(template):
    template.has_resource_properties(
        "AWS::SQS::Queue", {"FifoQueue": True, "ContentBasedDeduplication": True, "VisibilityTimeout": 360}
    )


def test_every_tick_body_is_unique_so_content_deduplication_never_drops_a_tick(template):
    schedule = list(template.find_resources("AWS::Scheduler::Schedule").values())[0]
    tick_body = json.loads(schedule["Properties"]["Target"]["Input"])
    assert tick_body["scheduled_time"] == "<aws.scheduler.scheduled-time>"


def test_the_session_table_uses_the_keys_the_session_storage_expects(template):
    template.has_resource_properties(
        "AWS::DynamoDB::Table",
        {
            "KeySchema": [
                {"AttributeName": "inbox_id", "KeyType": "HASH"},
                {"AttributeName": "record_key", "KeyType": "RANGE"},
            ]
        },
    )


def test_a_schedule_sends_a_tick_for_the_support_desk_session_every_minute(template):
    schedules = list(template.find_resources("AWS::Scheduler::Schedule").values())
    assert len(schedules) == 1
    properties = schedules[0]["Properties"]
    assert properties["ScheduleExpression"] == "rate(1 minute)"
    assert properties["Target"]["SqsParameters"] == {"MessageGroupId": "support-desk"}
    tick_body = json.loads(properties["Target"]["Input"])
    assert tick_body["session_id"] == "support-desk"
    assert tick_body["input"] == {"kind": "tick"}


def test_the_function_can_use_the_table_and_does_not_get_more_than_it_needs(template):
    statements = []
    for policy in template.find_resources("AWS::IAM::Policy").values():
        statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    table_statement = [s for s in statements if "dynamodb:PutItem" in s["Action"]][0]
    assert sorted(table_statement["Action"]) == ["dynamodb:DeleteItem", "dynamodb:GetItem", "dynamodb:PutItem"]


def test_the_model_key_is_read_from_the_secret_at_run_time_and_never_placed_in_the_template():
    secret_template = Template.from_stack(
        ShortRunDeskStack(cdk.App(context={"openai_secret_id": "acc-dogfood/openai"}), "SecretStack")
    )
    functions = secret_template.find_resources("AWS::Lambda::Function")
    variables = [
        function["Properties"]["Environment"]["Variables"]
        for function in functions.values()
        if "TACTUS_SESSION_TABLE" in function["Properties"].get("Environment", {}).get("Variables", {})
    ][0]
    assert variables["TACTUS_MODEL_KEY_SECRET_ID"] == "acc-dogfood/openai"
    assert "OPENAI_API_KEY" not in variables
    assert "secretsmanager:GetSecretValue" in json.dumps(secret_template.to_json())


def test_the_tick_schedule_is_deleted_before_the_function_log_group(template):
    schedule = list(template.find_resources("AWS::Scheduler::Schedule").values())[0]
    log_group_logical_ids = list(template.find_resources("AWS::Logs::LogGroup").keys())
    assert set(schedule["DependsOn"]) & set(log_group_logical_ids)


def test_the_queue_feeds_the_live_alias_of_a_published_version_not_latest(template):
    aliases = template.find_resources("AWS::Lambda::Alias")
    assert [alias["Properties"]["Name"] for alias in aliases.values()] == ["live"]
    alias_logical_id = next(iter(aliases))
    mappings = list(template.find_resources("AWS::Lambda::EventSourceMapping").values())
    assert len(mappings) == 1
    function_name = json.dumps(mappings[0]["Properties"]["FunctionName"])
    assert alias_logical_id in function_name and ":live" in function_name
    assert len(template.find_resources("AWS::Lambda::Version")) == 1
