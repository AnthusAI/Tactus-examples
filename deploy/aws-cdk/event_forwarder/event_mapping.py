import json

SQS_EVENT_SOURCE = "aws:sqs"
EVENTBRIDGE_SCHEDULED_EVENT_SOURCE = "aws.events"


class UnmappableEventError(ValueError):
    pass


def parse_message_body_as_event(message_body):
    try:
        parsed_body = json.loads(message_body)
    except (TypeError, ValueError) as parse_error:
        raise UnmappableEventError("The message body is not JSON") from parse_error
    if not isinstance(parsed_body, dict):
        raise UnmappableEventError("The message body must be a JSON object")
    return parsed_body


def map_sqs_record_to_event(sqs_record, dedupe_field_name=None):
    event = parse_message_body_as_event(sqs_record.get("body"))
    if dedupe_field_name:
        event.setdefault(dedupe_field_name, sqs_record.get("messageId"))
    return event


def map_eventbridge_event_to_event(
    eventbridge_event, heartbeat_source_name, dedupe_field_name=None
):
    detail = eventbridge_event.get("detail")
    if isinstance(detail, dict) and isinstance(detail.get("source"), str) and detail["source"]:
        event = dict(detail)
    else:
        event = {
            "source": heartbeat_source_name,
            "detail_type": eventbridge_event.get("detail-type"),
            "eventbridge_source": eventbridge_event.get("source"),
            "eventbridge_time": eventbridge_event.get("time"),
        }
    if dedupe_field_name:
        event.setdefault(dedupe_field_name, eventbridge_event.get("id"))
    return event


def is_sqs_batch(lambda_event):
    records = lambda_event.get("Records")
    return (
        isinstance(records, list)
        and bool(records)
        and all(record.get("eventSource") == SQS_EVENT_SOURCE for record in records)
    )


def is_fifo_sqs_record(sqs_record):
    return str(sqs_record.get("eventSourceARN", "")).endswith(".fifo")
