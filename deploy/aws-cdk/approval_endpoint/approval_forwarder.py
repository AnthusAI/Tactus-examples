import base64
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import unquote

import boto3
from botocore.exceptions import ClientError

CALLBACK_PATH_PATTERN = re.compile(r"^/+callbacks/([A-Za-z0-9_\-=+/.]{1,2048})$")
REGION_ENVIRONMENT_VARIABLE = "COGNITO_REGION"
CLIENT_ID_ENVIRONMENT_VARIABLE = "COGNITO_CLIENT_ID"
TABLE_NAME_ENVIRONMENT_VARIABLE = "APPROVAL_TABLE_NAME"
PAGE_PATH = Path(__file__).with_name("approvals.html")
MAXIMUM_RESULT_BYTES = 256 * 1024

CLIENT_ERROR_CODE_TO_STATUS = {
    "ResourceNotFoundException": 404,
    "CallbackTimeoutException": 410,
    "InvalidParameterValueException": 400,
    "TooManyRequestsException": 429,
}


def create_lambda_client():
    return boto3.client("lambda")


def create_cognito_client():
    return boto3.client("cognito-idp", region_name=os.environ[REGION_ENVIRONMENT_VARIABLE])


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
                "answered_at": int(item["answered_at"]) if "answered_at" in item else None,
                "answered_by": item.get("answered_by"),
            }
        )
    requests.sort(key=lambda request: request["created_at"], reverse=True)
    return requests


def mark_answered(callback_identifier, answer, person):
    approval_table = load_approval_table()
    if approval_table is None:
        return
    try:
        approval_table.update_item(
            Key={"callback_id": callback_identifier},
            UpdateExpression="SET #status = :answered, answer_json = :answer, answered_at = :now, answered_by = :by",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":answered": "answered",
                ":answer": json.dumps(answer),
                ":now": int(time.time()),
                ":by": person,
            },
        )
    except Exception:  # The callback is already completed; the list is a convenience.
        pass


def build_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }


def authenticate(headers):
    """Returns the signed-in person for a valid Cognito access token, else None.

    Cognito itself checks the token (signature, expiry, revocation, and that it belongs to
    this user pool), so the function needs no JWT library.
    """
    authorization_header = {name.lower(): value for name, value in (headers or {}).items()}.get(
        "authorization", ""
    )
    scheme, _, presented_token = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not presented_token:
        return None
    try:
        user = create_cognito_client().get_user(AccessToken=presented_token)
    except ClientError:
        return None
    attributes = {item["Name"]: item["Value"] for item in user.get("UserAttributes", [])}
    return {
        "username": user["Username"],
        "sub": attributes.get("sub", ""),
        "email": attributes.get("email", ""),
    }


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
        if raw_path.rstrip("/") == "/config":
            return build_response(
                200,
                {
                    "region": os.environ[REGION_ENVIRONMENT_VARIABLE],
                    "client_id": os.environ[CLIENT_ID_ENVIRONMENT_VARIABLE],
                },
            )
        if raw_path.rstrip("/") == "/requests":
            if not authenticate(event.get("headers")):
                return build_response(401, {"error": "Sign in required"})
            return build_response(200, {"requests": list_requests()})
    if request_http.get("method") != "POST":
        return build_response(405, {"error": "Use POST /callbacks/<callback_id>"})

    # The page percent-encodes the id (callback ids are base64 and contain "/", "+" and "="), and a
    # function URL passes the raw path through unchanged.
    path_match = CALLBACK_PATH_PATTERN.match(unquote(event.get("rawPath", "")))
    if not path_match:
        return build_response(404, {"error": "Use POST /callbacks/<callback_id>"})

    person = authenticate(event.get("headers"))
    if not person:
        return build_response(401, {"error": "Sign in required"})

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

    mark_answered(callback_identifier, parsed_answer, person)
    return build_response(200, {"callback_id": callback_identifier, "status": "sent"})
