import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "function"))

import pending_approvals  # noqa: E402


def test_record_notice_writes_a_pending_item(monkeypatch):
    table = MagicMock()
    monkeypatch.setenv("APPROVAL_TABLE_NAME", "approvals")
    monkeypatch.setattr(
        pending_approvals.boto3,
        "resource",
        lambda _name: SimpleNamespace(Table=lambda table_name: table),
    )
    notice = SimpleNamespace(
        callback_id="cb-1",
        timeout_seconds=3600,
        to_dict=lambda: {"callback_id": "cb-1", "request_type": "approval"},
    )
    pending_approvals.record_notice(notice)
    item = table.put_item.call_args.kwargs["Item"]
    assert item["callback_id"] == "cb-1"
    assert item["status"] == "pending"
    assert item["expires_at_epoch"] == item["created_at"] + 3600
    assert json.loads(item["notice_json"])["request_type"] == "approval"
