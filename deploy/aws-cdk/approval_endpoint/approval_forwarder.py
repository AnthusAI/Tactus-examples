import base64
import hmac
import json
import os
import re

import boto3
from botocore.exceptions import ClientError

CALLBACK_PATH_PATTERN = re.compile(r"^/+callbacks/([A-Za-z0-9_\-=+/.]{1,2048})$")
TOKEN_SECRET_ARN_ENVIRONMENT_VARIABLE = "APPROVAL_TOKEN_SECRET_ARN"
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

    return build_response(200, {"callback_id": callback_identifier, "status": "sent"})
