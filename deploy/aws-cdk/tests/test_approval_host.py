import json
from unittest.mock import MagicMock

import approval_host
import pytest
from botocore.exceptions import ClientError

EXPECTED_TOKEN = "expected-secret-token"


@pytest.fixture
def stubbed_services(monkeypatch):
    monkeypatch.setenv("APPROVAL_TOKEN_SECRET_ARN", "arn:aws:secretsmanager:us-east-1:1:secret:t")
    monkeypatch.setattr(approval_host, "cached_approval_token", EXPECTED_TOKEN)
    stubbed_table = MagicMock()
    stubbed_lambda_client = MagicMock()
    monkeypatch.setattr(approval_host, "create_table", lambda: stubbed_table)
    monkeypatch.setattr(approval_host, "create_lambda_client", lambda: stubbed_lambda_client)
    return stubbed_table, stubbed_lambda_client


def build_event(method, path, body=None, token=EXPECTED_TOKEN):
    headers = {"authorization": f"Bearer {token}"} if token else {}
    return {
        "rawPath": path,
        "requestContext": {"http": {"method": method}},
        "headers": headers,
        "body": json.dumps(body) if body is not None else None,
    }


def test_the_page_is_served_without_a_token(stubbed_services):
    response = approval_host.handler(build_event("GET", "/", token=None), None)
    assert response["statusCode"] == 200
    assert "text/html" in response["headers"]["content-type"]
    assert "Tactus approvals" in response["body"]


def test_listing_requires_the_token(stubbed_services):
    response = approval_host.handler(build_event("GET", "/api/approvals", token="wrong"), None)
    assert response["statusCode"] == 401


def test_listing_returns_newest_first(stubbed_services):
    stubbed_table, _ = stubbed_services
    stubbed_table.scan.return_value = {
        "Items": [
            {"callback_id": "older", "requested_at_epoch_ms": 1},
            {"callback_id": "newer", "requested_at_epoch_ms": 2},
        ]
    }
    response = approval_host.handler(build_event("GET", "/api/approvals"), None)
    assert [item["callback_id"] for item in json.loads(response["body"])["approvals"]] == ["newer", "older"]


def test_approving_completes_the_callback_and_records_the_decision(stubbed_services):
    stubbed_table, stubbed_lambda_client = stubbed_services
    response = approval_host.handler(
        build_event("POST", "/api/approvals/abc123/decision", {"approved": True, "note": "ok"}), None
    )
    assert response["statusCode"] == 200
    stubbed_lambda_client.send_durable_execution_callback_success.assert_called_once_with(
        CallbackId="abc123", Result=b'{"approved": true}'
    )
    assert stubbed_table.update_item.call_args.kwargs["ExpressionAttributeValues"][":status"] == "approved"


def test_denying_sends_approved_false(stubbed_services):
    _, stubbed_lambda_client = stubbed_services
    approval_host.handler(build_event("POST", "/api/approvals/abc123/decision", {"approved": False}), None)
    assert stubbed_lambda_client.send_durable_execution_callback_success.call_args.kwargs["Result"] == b'{"approved": false}'


def test_a_timed_out_callback_is_marked_expired(stubbed_services):
    stubbed_table, stubbed_lambda_client = stubbed_services
    stubbed_lambda_client.send_durable_execution_callback_success.side_effect = ClientError(
        {"Error": {"Code": "CallbackTimeoutException"}}, "SendDurableExecutionCallbackSuccess"
    )
    response = approval_host.handler(build_event("POST", "/api/approvals/abc123/decision", {"approved": True}), None)
    assert response["statusCode"] == 410
    assert stubbed_table.update_item.call_args.kwargs["ExpressionAttributeValues"][":status"] == "expired"


def test_a_decision_must_be_a_boolean(stubbed_services):
    response = approval_host.handler(
        build_event("POST", "/api/approvals/abc123/decision", {"approved": "yes"}), None
    )
    assert response["statusCode"] == 400
