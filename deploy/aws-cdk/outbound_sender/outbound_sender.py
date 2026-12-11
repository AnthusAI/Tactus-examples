import json
import logging

logger = logging.getLogger()
logger.setLevel(logging.INFO)

OUTBOUND_LOG_MARKER = "Outbound message"


def log_outbound_message(sqs_record):
    outbound_message = json.loads(sqs_record["body"])
    if not isinstance(outbound_message, dict):
        raise ValueError("An outbound message must be a JSON object")
    logger.info(
        "%s channel=%s id=%s to=%s body=%s",
        OUTBOUND_LOG_MARKER,
        outbound_message.get("channel"),
        outbound_message.get("id"),
        outbound_message.get("to"),
        outbound_message.get("body"),
    )


def handler(lambda_event, context):
    failed_message_identifiers = []
    for sqs_record in lambda_event.get("Records", []):
        try:
            log_outbound_message(sqs_record)
        except (ValueError, KeyError):
            logger.exception("Could not read outbound message %s", sqs_record.get("messageId"))
            failed_message_identifiers.append(sqs_record.get("messageId"))
    return {
        "batchItemFailures": [
            {"itemIdentifier": identifier} for identifier in failed_message_identifiers
        ]
    }
