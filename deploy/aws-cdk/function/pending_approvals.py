"""Records each approval request in DynamoDB so the approvals page can list it.

Tactus calls record_notice(notice) for every Human.* request (see
TACTUS_APPROVAL_HANDLER in the Dockerfile). If the write fails the dispatch fails, so the
execution does not wait on a request that nobody can see.
"""

import json
import os
import time

import boto3

TABLE_NAME_ENVIRONMENT_VARIABLE = "APPROVAL_TABLE_NAME"
RETENTION_SECONDS = 30 * 24 * 3600


def record_notice(notice):
    table = boto3.resource("dynamodb").Table(os.environ[TABLE_NAME_ENVIRONMENT_VARIABLE])
    now = int(time.time())
    table.put_item(
        Item={
            "callback_id": notice.callback_id,
            "status": "pending",
            "created_at": now,
            "expires_at_epoch": now + int(notice.timeout_seconds)
            if notice.timeout_seconds
            else 0,
            "notice_json": json.dumps(notice.to_dict(), default=str),
            "expires_at_ttl": now + RETENTION_SECONDS,
        }
    )
