import base64
import json
from unittest.mock import MagicMock

import approval_forwarder
import pytest
from botocore.exceptions import ClientError

EXPECTED_TOKEN = "expected-secret-token"


@pytest.fixture
def stubbed_clients(monkeypatch):
    monkeypatch.setenv("APPROVAL_TOKEN_SECRET_ARN", "arn:aws:secretsmanager:us-east-1:1:secret:t")
    monkeypatch.setattr(approval_forwarder, "cached_approval_token", None)
    stubbed_lambda_client = MagicMock()
    stubbed_secrets_client = MagicMock()
    stubbed_secrets_client.get_secret_value.return_value = {"SecretString": EXPECTED_TOKEN}
    monkeypatch.setattr(approval_forwarder, "create_lambda_client", lambda: stubbed_lambda_client)
    monkeypatch.setattr(approval_forwarder, "create_secrets_client", lambda: stubbed_secrets_client)
    return stubbed_lambda_client, stubbed_secrets_client


def build_event(
    callback_identifier="abc123",
    body='{"approved": true}',
    method="POST",
    token=EXPECTED_TOKEN,
    raw_path=None,
    base64_encode=False,
):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return {
        "rawPath": raw_path if raw_path is not None else f"/callbacks/{callback_identifier}",
        "requestContext": {"http": {"method": method}},
        "headers": headers,
        "body": base64.b64encode(body.encode()).decode() if base64_encode else body,
        "isBase64Encoded": base64_encode,
    }


def client_error(error_code):
    return ClientError({"Error": {"Code": error_code, "Message": "x"}}, "SendCallback")


def test_valid_request_forwards_the_answer_as_callback_success(stubbed_clients):
    stubbed_lambda_client, _ = stubbed_clients

    response = approval_forwarder.handler(build_event(), None)

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"callback_id": "abc123", "status": "sent"}
    stubbed_lambda_client.send_durable_execution_callback_success.assert_called_once_with(
        CallbackId="abc123", Result=b'{"approved": true}'
    )


def test_base64_encoded_bodies_are_decoded(stubbed_clients):
    stubbed_lambda_client, _ = stubbed_clients

    response = approval_forwarder.handler(
        build_event(body='{"approved": false}', base64_encode=True), None
    )

    assert response["statusCode"] == 200
    stubbed_lambda_client.send_durable_execution_callback_success.assert_called_once_with(
        CallbackId="abc123", Result=b'{"approved": false}'
    )


def test_missing_wrong_or_non_bearer_tokens_are_rejected_without_calling_lambda(stubbed_clients):
    stubbed_lambda_client, _ = stubbed_clients
    wrong_token_event = build_event(token="wrong")
    missing_token_event = build_event(token=None)
    basic_scheme_event = build_event()
    basic_scheme_event["headers"]["Authorization"] = f"Basic {EXPECTED_TOKEN}"

    for rejected_event in (wrong_token_event, missing_token_event, basic_scheme_event):
        assert approval_forwarder.handler(rejected_event, None)["statusCode"] == 401

    stubbed_lambda_client.send_durable_execution_callback_success.assert_not_called()


def test_authorization_header_name_is_case_insensitive(stubbed_clients):
    event = build_event(token=None)
    event["headers"]["AUTHORIZATION"] = f"bearer {EXPECTED_TOKEN}"

    assert approval_forwarder.handler(event, None)["statusCode"] == 200


def test_token_is_read_from_secrets_manager_once(stubbed_clients):
    _, stubbed_secrets_client = stubbed_clients

    approval_forwarder.handler(build_event(), None)
    approval_forwarder.handler(build_event(), None)

    stubbed_secrets_client.get_secret_value.assert_called_once()


def test_wrong_method_and_wrong_path_are_rejected(stubbed_clients):
    assert approval_forwarder.handler(build_event(method="GET"), None)["statusCode"] == 405
    assert approval_forwarder.handler(build_event(raw_path="/other"), None)["statusCode"] == 404
    assert (
        approval_forwarder.handler(build_event(raw_path="/callbacks/"), None)["statusCode"] == 404
    )


def test_a_doubled_slash_from_a_trailing_slash_in_the_endpoint_url_is_accepted(stubbed_clients):
    stubbed_lambda_client, _ = stubbed_clients

    response = approval_forwarder.handler(build_event(raw_path="//callbacks/abc123"), None)

    assert response["statusCode"] == 200
    assert (
        stubbed_lambda_client.send_durable_execution_callback_success.call_args.kwargs["CallbackId"]
        == "abc123"
    )


def test_non_json_body_is_rejected(stubbed_clients):
    stubbed_lambda_client, _ = stubbed_clients

    assert approval_forwarder.handler(build_event(body="yes"), None)["statusCode"] == 400
    assert approval_forwarder.handler(build_event(body=""), None)["statusCode"] == 400
    stubbed_lambda_client.send_durable_execution_callback_success.assert_not_called()


def test_oversized_answer_is_rejected(stubbed_clients):
    oversized_body = json.dumps({"value": "x" * (approval_forwarder.MAXIMUM_RESULT_BYTES + 1)})

    assert approval_forwarder.handler(build_event(body=oversized_body), None)["statusCode"] == 413


@pytest.mark.parametrize(
    "error_code,expected_status",
    [
        ("ResourceNotFoundException", 404),
        ("CallbackTimeoutException", 410),
        ("InvalidParameterValueException", 400),
        ("TooManyRequestsException", 429),
        ("ServiceException", 502),
    ],
)
def test_lambda_errors_map_to_http_statuses(stubbed_clients, error_code, expected_status):
    stubbed_lambda_client, _ = stubbed_clients
    stubbed_lambda_client.send_durable_execution_callback_success.side_effect = client_error(
        error_code
    )

    response = approval_forwarder.handler(build_event(), None)

    assert response["statusCode"] == expected_status
    assert json.loads(response["body"]) == {"error": error_code}


class FakeApprovalTable:
    def __init__(self, items=None):
        self.items = items or []
        self.updates = []

    def scan(self, **_arguments):
        return {"Items": self.items}

    def update_item(self, **arguments):
        self.updates.append(arguments)


def build_get_event(raw_path, token=EXPECTED_TOKEN):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return {
        "rawPath": raw_path,
        "requestContext": {"http": {"method": "GET"}},
        "headers": headers,
    }


def test_get_root_serves_the_approvals_page_without_a_token(stubbed_clients):
    response = approval_forwarder.handler(build_get_event("/", token=None), None)
    assert response["statusCode"] == 200
    assert response["headers"]["content-type"].startswith("text/html")
    assert "Tactus approvals" in response["body"]


def test_get_requests_needs_the_token(stubbed_clients):
    response = approval_forwarder.handler(build_get_event("/requests", token="wrong"), None)
    assert response["statusCode"] == 401


def test_get_requests_lists_newest_first(stubbed_clients, monkeypatch):
    table = FakeApprovalTable(
        [
            {"callback_id": "old", "status": "pending", "created_at": 1, "notice_json": "{}"},
            {
                "callback_id": "new",
                "status": "answered",
                "created_at": 2,
                "notice_json": '{"request_type": "approve"}',
                "answer_json": '{"approved": true}',
            },
        ]
    )
    monkeypatch.setattr(approval_forwarder, "load_approval_table", lambda: table)
    response = approval_forwarder.handler(build_get_event("/requests"), None)
    body = json.loads(response["body"])
    assert [request["callback_id"] for request in body["requests"]] == ["new", "old"]
    assert body["requests"][0]["answer"] == {"approved": True}
    assert body["requests"][0]["notice"]["request_type"] == "approve"


def test_a_successful_answer_marks_the_request_answered(stubbed_clients, monkeypatch):
    table = FakeApprovalTable()
    monkeypatch.setattr(approval_forwarder, "load_approval_table", lambda: table)
    response = approval_forwarder.handler(build_event(callback_identifier="abc123"), None)
    assert response["statusCode"] == 200
    assert table.updates[0]["Key"] == {"callback_id": "abc123"}
    assert json.loads(table.updates[0]["ExpressionAttributeValues"][":answer"]) == {
        "approved": True
    }


def test_a_rejected_callback_is_not_marked_answered(stubbed_clients, monkeypatch):
    stubbed_lambda_client, _ = stubbed_clients
    stubbed_lambda_client.send_durable_execution_callback_success.side_effect = ClientError(
        {"Error": {"Code": "CallbackTimeoutException"}}, "SendDurableExecutionCallbackSuccess"
    )
    table = FakeApprovalTable()
    monkeypatch.setattr(approval_forwarder, "load_approval_table", lambda: table)
    response = approval_forwarder.handler(build_event(), None)
    assert response["statusCode"] == 410
    assert table.updates == []
