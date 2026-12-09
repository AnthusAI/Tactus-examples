import json
import logging
import os

from event_mapping import (
    UnmappableEventError,
    is_fifo_sqs_record,
    is_sqs_batch,
    map_eventbridge_event_to_event,
    map_sqs_record_to_event,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEFAULT_HEARTBEAT_SOURCE_NAME = "heartbeat"

cached_inbox_forwarder = None


def read_comma_separated_environment_value(variable_name):
    raw_value = os.environ.get(variable_name, "")
    names = [name.strip() for name in raw_value.split(",") if name.strip()]
    return names or None


def build_inbox_forwarder():
    import boto3
    from tactus.adapters.aws_durable.reactive_dynamodb_store import DynamoDbReactiveStore
    from tactus.adapters.aws_durable.reactive_forwarder import (
        InboxForwarder,
        lambda_callback_completer,
    )

    table = boto3.resource("dynamodb").Table(os.environ["TACTUS_REACTIVE_TABLE_NAME"])
    return InboxForwarder(
        DynamoDbReactiveStore(table, os.environ["TACTUS_REACTIVE_INBOX_ID"]),
        lambda_callback_completer(boto3.client("lambda")),
        dedupe_by=os.environ.get("TACTUS_FORWARDER_DEDUPE_BY") or None,
        accepted_sources=read_comma_separated_environment_value(
            "TACTUS_FORWARDER_ACCEPTED_SOURCES"
        ),
    )


def get_inbox_forwarder():
    global cached_inbox_forwarder
    if cached_inbox_forwarder is None:
        cached_inbox_forwarder = build_inbox_forwarder()
    return cached_inbox_forwarder


def forward_sqs_batch(lambda_event, inbox_forwarder, dedupe_field_name):
    failed_message_identifiers = []
    fifo_batch_has_failed = False
    for sqs_record in lambda_event["Records"]:
        message_identifier = sqs_record["messageId"]
        if fifo_batch_has_failed:
            failed_message_identifiers.append(message_identifier)
            continue
        try:
            inbox_forwarder.forward(map_sqs_record_to_event(sqs_record, dedupe_field_name))
        except UnmappableEventError as mapping_error:
            logger.error("Rejected message %s: %s", message_identifier, mapping_error)
            failed_message_identifiers.append(message_identifier)
        except Exception:
            logger.exception("Could not forward message %s", message_identifier)
            failed_message_identifiers.append(message_identifier)
        if failed_message_identifiers and is_fifo_sqs_record(sqs_record):
            fifo_batch_has_failed = True
    return {
        "batchItemFailures": [
            {"itemIdentifier": identifier} for identifier in failed_message_identifiers
        ]
    }


def handler(lambda_event, context):
    dedupe_field_name = os.environ.get("TACTUS_FORWARDER_DEDUPE_BY") or None
    inbox_forwarder = get_inbox_forwarder()
    if is_sqs_batch(lambda_event):
        return forward_sqs_batch(lambda_event, inbox_forwarder, dedupe_field_name)
    mapped_event = map_eventbridge_event_to_event(
        lambda_event,
        os.environ.get("TACTUS_FORWARDER_HEARTBEAT_SOURCE") or DEFAULT_HEARTBEAT_SOURCE_NAME,
        dedupe_field_name,
    )
    forward_result = inbox_forwarder.forward(mapped_event)
    logger.info(
        json.dumps(
            {
                "forwarded_source": mapped_event["source"],
                "stored": forward_result.stored,
                "completed_callback_id": forward_result.completed_callback_id,
                "callback_already_gone": forward_result.callback_already_gone,
            }
        )
    )
    return {"stored": forward_result.stored}
