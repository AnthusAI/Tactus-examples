import base64
import gzip
import json
import os
import re
import time

import boto3
from botocore.exceptions import ClientError

TABLE_NAME_ENVIRONMENT_VARIABLE = "PENDING_APPROVALS_TABLE_NAME"
APPROVAL_LOG_LINE_PATTERN = re.compile(
    r"Durable approval requested:\s*callback_id=(?P<callback_id>\S+)(?P<detail>.*)"
)


def create_table():
    return boto3.resource("dynamodb").Table(os.environ[TABLE_NAME_ENVIRONMENT_VARIABLE])


def extract_log_text(log_message):
    try:
        parsed_message = json.loads(log_message)
    except ValueError:
        return log_message
    if isinstance(parsed_message, dict) and isinstance(parsed_message.get("message"), str):
        return parsed_message["message"]
    return log_message


def decode_subscription_payload(event):
    compressed_payload = base64.b64decode(event["awslogs"]["data"])
    return json.loads(gzip.decompress(compressed_payload))


def handler(event, context):
    table = create_table()
    recorded_callback_identifiers = []
    for log_event in decode_subscription_payload(event).get("logEvents", []):
        match = APPROVAL_LOG_LINE_PATTERN.search(extract_log_text(log_event["message"]))
        if not match:
            continue
        callback_identifier = match.group("callback_id").strip(",;")
        try:
            table.put_item(
                Item={
                    "callback_id": callback_identifier,
                    "status": "pending",
                    "detail": match.group("detail").strip(),
                    "requested_at_epoch_ms": int(log_event.get("timestamp", time.time() * 1000)),
                },
                ConditionExpression="attribute_not_exists(callback_id)",
            )
        except ClientError as client_error:
            if client_error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        recorded_callback_identifiers.append(callback_identifier)
    return {"recorded": recorded_callback_identifiers}

