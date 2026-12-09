import hmac
import json
import os
import re
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

TABLE_NAME_ENVIRONMENT_VARIABLE = "PENDING_APPROVALS_TABLE_NAME"
TOKEN_SECRET_ARN_ENVIRONMENT_VARIABLE = "APPROVAL_TOKEN_SECRET_ARN"
FUNCTION_NAME_ENVIRONMENT_VARIABLE = "PROCEDURE_FUNCTION_NAME"
DECISION_PATH_PATTERN = re.compile(r"^/api/approvals/([A-Za-z0-9_\-=+/.]{1,2048})/decision$")
PAGE_HTML_PATH = Path(__file__).resolve().parent / "index.html"
MAXIMUM_NOTE_LENGTH = 500

CLIENT_ERROR_CODE_TO_STATUS = {
    "ResourceNotFoundException": 404,
    "CallbackTimeoutException": 410,
    "InvalidParameterValueException": 400,
    "TooManyRequestsException": 429,
}

cached_approval_token = None


def create_table():
    return boto3.resource("dynamodb").Table(os.environ[TABLE_NAME_ENVIRONMENT_VARIABLE])


def create_lambda_client():
    return boto3.client("lambda")


def create_secrets_client():
    return boto3.client("secretsmanager")


def load_approval_token():
    global cached_approval_token
    if cached_approval_token is None:
        cached_approval_token = create_secrets_client().get_secret_value(
            SecretId=os.environ[TOKEN_SECRET_ARN_ENVIRONMENT_VARIABLE]
        )["SecretString"]
    return cached_approval_token


def build_json_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body, default=str),
    }


def build_page_response():
    return {
        "statusCode": 200,
        "headers": {
            "content-type": "text/html; charset=utf-8",
            "cache-control": "no-store",
            "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'",
        },
        "body": PAGE_HTML_PATH.read_text(encoding="utf-8"),
    }


def is_authorized(headers):
    authorization_header = {name.lower(): value for name, value in (headers or {}).items()}.get(
        "authorization", ""
    )
    scheme, _, presented_token = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not presented_token:
        return False
    return hmac.compare_digest(presented_token.encode(), load_approval_token().encode())


def list_approvals():
    scanned_items = create_table().scan()["Items"]
    return sorted(scanned_items, key=lambda item: item.get("requested_at_epoch_ms", 0), reverse=True)


def record_decision(callback_identifier, new_status, note):
    create_table().update_item(
        Key={"callback_id": callback_identifier},
        UpdateExpression="SET #status = :status, note = :note, decided_at_epoch_ms = :decided_at",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": new_status,
            ":note": note,
            ":decided_at": int(time.time() * 1000),
        },
    )


def decide(callback_identifier, request_body):
    try:
        parsed_body = json.loads(request_body or "")
        approved = parsed_body["approved"]
    except (ValueError, KeyError, TypeError):
        return build_json_response(400, {"error": 'Send JSON like {"approved": true}'})
    if not isinstance(approved, bool):
        return build_json_response(400, {"error": "approved must be true or false"})
    note = str(parsed_body.get("note", ""))[:MAXIMUM_NOTE_LENGTH]

    try:
        create_lambda_client().send_durable_execution_callback_success(
            CallbackId=callback_identifier, Result=json.dumps({"approved": approved}).encode()
        )
    except ClientError as client_error:
        error_code = client_error.response.get("Error", {}).get("Code", "")
        if error_code == "CallbackTimeoutException":
            record_decision(callback_identifier, "expired", note)
        return build_json_response(
            CLIENT_ERROR_CODE_TO_STATUS.get(error_code, 502), {"error": error_code or "ClientError"}
        )

    record_decision(callback_identifier, "approved" if approved else "denied", note)
    return build_json_response(200, {"callback_id": callback_identifier, "approved": approved})


def handler(event, context):
    request_http = (event.get("requestContext") or {}).get("http") or {}
    method = request_http.get("method")
    path = event.get("rawPath", "")

    if method == "GET" and path in ("/", ""):
        return build_page_response()

    if not is_authorized(event.get("headers")):
        return build_json_response(401, {"error": "Missing or invalid bearer token"})

    if method == "GET" and path == "/api/approvals":
        return build_json_response(200, {"approvals": list_approvals()})

    decision_match = DECISION_PATH_PATTERN.match(path)
    if method == "POST" and decision_match:
        return decide(decision_match.group(1), event.get("body"))

    return build_json_response(404, {"error": "Not found"})
