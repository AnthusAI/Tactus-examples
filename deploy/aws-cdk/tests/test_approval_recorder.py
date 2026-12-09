import base64
import gzip
import json
from unittest.mock import MagicMock

import approval_recorder
from botocore.exceptions import ClientError


def build_subscription_event(log_messages):
    payload = {"logEvents": [{"timestamp": 1000 + index, "message": message} for index, message in enumerate(log_messages)]}
    return {"awslogs": {"data": base64.b64encode(gzip.compress(json.dumps(payload).encode())).decode()}}


def test_json_formatted_log_lines_are_recorded_as_pending(monkeypatch):
    stubbed_table = MagicMock()
    monkeypatch.setattr(approval_recorder, "create_table", lambda: stubbed_table)
    log_message = json.dumps({"message": "Durable approval requested: callback_id=abc123 timeout=24h"})
    result = approval_recorder.handler(build_subscription_event([log_message, "unrelated line"]), None)
    assert result == {"recorded": ["abc123"]}
    recorded_item = stubbed_table.put_item.call_args.kwargs["Item"]
    assert recorded_item["status"] == "pending"
    assert recorded_item["detail"] == "timeout=24h"


def test_a_repeated_log_line_does_not_overwrite_the_record(monkeypatch):
    stubbed_table = MagicMock()
    stubbed_table.put_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem"
    )
    monkeypatch.setattr(approval_recorder, "create_table", lambda: stubbed_table)
    result = approval_recorder.handler(
        build_subscription_event(["Durable approval requested: callback_id=abc123"]), None
    )
    assert result == {"recorded": ["abc123"]}
