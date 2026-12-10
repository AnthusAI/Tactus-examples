import hashlib
import json
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from short_run_demo.stack import ShortRunDeskStack

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CHAPTER_PROCEDURE_PATH = REPOSITORY_ROOT / "08-reactive-agents" / "01-short-run-support-agent.tac"
SHA256_OF_TACTUS_EXAMPLE_87 = "3587493545f51de46b16d6d15dbf1166f15e363dbcf96f2da25aafb832e26921"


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


def test_the_queue_does_not_drop_repeated_ticks_as_duplicates(template):
    for queue in template.find_resources("AWS::SQS::Queue").values():
        assert queue["Properties"].get("ContentBasedDeduplication") is not True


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
    assert json.loads(properties["Target"]["Input"]) == {"session_id": "support-desk", "input": {"kind": "tick"}}


def test_the_function_can_use_the_table_and_does_not_get_more_than_it_needs(template):
    statements = []
    for policy in template.find_resources("AWS::IAM::Policy").values():
        statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    table_statement = [s for s in statements if "dynamodb:PutItem" in s["Action"]][0]
    assert sorted(table_statement["Action"]) == ["dynamodb:DeleteItem", "dynamodb:GetItem", "dynamodb:PutItem"]
