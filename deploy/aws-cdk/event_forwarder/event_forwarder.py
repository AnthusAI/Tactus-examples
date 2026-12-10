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

DEAD_LETTER_QUEUE_URL_ENVIRONMENT_VARIABLE = "TACTUS_FORWARDER_DEAD_LETTER_QUEUE_URL"
PERMANENTLY_REJECTED_EVENT_ERRORS = (UnmappableEventError, ValueError, TypeError)

cached_inbox_forwarder = None
cached_sqs_client = None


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


def get_sqs_client():
    global cached_sqs_client
    if cached_sqs_client is None:
        import boto3

        cached_sqs_client = boto3.client("sqs")
    return cached_sqs_client


def move_rejected_record_to_dead_letter_queue(sqs_record, rejection_reason):
    dead_letter_queue_url = os.environ.get(DEAD_LETTER_QUEUE_URL_ENVIRONMENT_VARIABLE)
    if not dead_letter_queue_url:
        return False
    message_arguments = {
        "QueueUrl": dead_letter_queue_url,
        "MessageBody": sqs_record.get("body") or "",
        "MessageAttributes": {
            "tactus_rejection_reason": {
                "DataType": "String",
                "StringValue": str(rejection_reason)[:1000] or "rejected",
            },
            "tactus_original_message_id": {
                "DataType": "String",
                "StringValue": sqs_record["messageId"],
            },
        },
    }
    if dead_letter_queue_url.endswith(".fifo"):
        message_group_identifier = (sqs_record.get("attributes") or {}).get("MessageGroupId")
        message_arguments["MessageGroupId"] = message_group_identifier or "rejected"
        message_arguments["MessageDeduplicationId"] = sqs_record["messageId"]
    try:
        get_sqs_client().send_message(**message_arguments)
    except Exception:
        logger.exception(
            "Could not move rejected message %s to the dead-letter queue", sqs_record["messageId"]
        )
        return False
    logger.warning(
        "Moved rejected message %s to the dead-letter queue: %s",
        sqs_record["messageId"],
        rejection_reason,
    )
    return True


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
        except PERMANENTLY_REJECTED_EVENT_ERRORS as rejection_error:
            logger.error("Rejected message %s: %s", message_identifier, rejection_error)
            if not move_rejected_record_to_dead_letter_queue(sqs_record, rejection_error):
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
