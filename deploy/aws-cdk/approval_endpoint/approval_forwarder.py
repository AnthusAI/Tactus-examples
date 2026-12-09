import base64
import hmac
import json
import os
import re
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

CALLBACK_PATH_PATTERN = re.compile(r"^/+callbacks/([A-Za-z0-9_\-=+/.]{1,2048})$")
TOKEN_SECRET_ARN_ENVIRONMENT_VARIABLE = "APPROVAL_TOKEN_SECRET_ARN"
TABLE_NAME_ENVIRONMENT_VARIABLE = "APPROVAL_TABLE_NAME"
PAGE_PATH = Path(__file__).with_name("approvals.html")
MAXIMUM_RESULT_BYTES = 256 * 1024

CLIENT_ERROR_CODE_TO_STATUS = {
    "ResourceNotFoundException": 404,
    "CallbackTimeoutException": 410,
    "InvalidParameterValueException": 400,
    "TooManyRequestsException": 429,
}

cached_approval_token = None


def create_lambda_client():
    return boto3.client("lambda")


def create_secrets_client():
    return boto3.client("secretsmanager")


def load_approval_table():
    table_name = os.environ.get(TABLE_NAME_ENVIRONMENT_VARIABLE)
    if not table_name:
        return None
    return boto3.resource("dynamodb").Table(table_name)


def build_page_response():
    return {
        "statusCode": 200,
        "headers": {"content-type": "text/html; charset=utf-8", "cache-control": "no-store"},
        "body": PAGE_PATH.read_text(encoding="utf-8"),
    }


def list_requests():
    approval_table = load_approval_table()
    if approval_table is None:
        return []
    scanned_items = []
    scan_arguments = {}
    while True:
        scan_response = approval_table.scan(**scan_arguments)
        scanned_items.extend(scan_response.get("Items", []))
        if "LastEvaluatedKey" not in scan_response:
            break
        scan_arguments["ExclusiveStartKey"] = scan_response["LastEvaluatedKey"]
    requests = []
    for item in scanned_items:
        requests.append(
            {
                "callback_id": item["callback_id"],
                "status": item.get("status", "pending"),
                "created_at": int(item.get("created_at", 0)),
                "expires_at_epoch": int(item.get("expires_at_epoch", 0)),
                "notice": json.loads(item.get("notice_json", "{}")),
                "answer": json.loads(item["answer_json"]) if "answer_json" in item else None,
            }
        )
    requests.sort(key=lambda request: request["created_at"], reverse=True)
    return requests


def mark_answered(callback_identifier, answer):
    approval_table = load_approval_table()
    if approval_table is None:
        return
    try:
        approval_table.update_item(
            Key={"callback_id": callback_identifier},
            UpdateExpression="SET #status = :answered, answer_json = :answer, answered_at = :now",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":answered": "answered",
                ":answer": json.dumps(answer),
                ":now": int(time.time()),
            },
        )
    except Exception:  # The callback is already completed; the list is a convenience.
        pass


def load_approval_token():
    global cached_approval_token
    if cached_approval_token is None:
        secret_response = create_secrets_client().get_secret_value(
            SecretId=os.environ[TOKEN_SECRET_ARN_ENVIRONMENT_VARIABLE]
        )
        cached_approval_token = secret_response["SecretString"]
    return cached_approval_token


def build_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }


def is_authorized(headers):
    authorization_header = {name.lower(): value for name, value in (headers or {}).items()}.get(
        "authorization", ""
    )
    scheme, _, presented_token = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not presented_token:
        return False
    return hmac.compare_digest(presented_token.encode(), load_approval_token().encode())


def decode_request_body(event):
    raw_body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw_body = base64.b64decode(raw_body).decode("utf-8")
    return raw_body


def handler(event, context):
    request_http = (event.get("requestContext") or {}).get("http") or {}
    if request_http.get("method") == "GET":
        raw_path = event.get("rawPath", "")
        if raw_path.strip("/") == "":
            return build_page_response()
        if raw_path.rstrip("/") == "/requests":
            if not is_authorized(event.get("headers")):
                return build_response(401, {"error": "Missing or invalid bearer token"})
            return build_response(200, {"requests": list_requests()})
    if request_http.get("method") != "POST":
        return build_response(405, {"error": "Use POST /callbacks/<callback_id>"})

    path_match = CALLBACK_PATH_PATTERN.match(event.get("rawPath", ""))
    if not path_match:
        return build_response(404, {"error": "Use POST /callbacks/<callback_id>"})

    if not is_authorized(event.get("headers")):
        return build_response(401, {"error": "Missing or invalid bearer token"})

    try:
        request_body = decode_request_body(event)
        parsed_answer = json.loads(request_body)
    except (ValueError, UnicodeDecodeError):
        return build_response(400, {"error": "The request body must be JSON"})

    callback_result = json.dumps(parsed_answer).encode("utf-8")
    if len(callback_result) > MAXIMUM_RESULT_BYTES:
        return build_response(413, {"error": "The answer is too large"})

    callback_identifier = path_match.group(1)
    try:
        create_lambda_client().send_durable_execution_callback_success(
            CallbackId=callback_identifier, Result=callback_result
        )
    except ClientError as client_error:
        error_code = client_error.response.get("Error", {}).get("Code", "")
        return build_response(
            CLIENT_ERROR_CODE_TO_STATUS.get(error_code, 502),
            {"error": error_code or "ClientError"},
        )

    mark_answered(callback_identifier, parsed_answer)
    return build_response(200, {"callback_id": callback_identifier, "status": "sent"})
