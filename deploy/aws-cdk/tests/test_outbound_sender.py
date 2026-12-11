import json
import logging

import outbound_sender


def sqs_record(message_identifier, body):
    return {"messageId": message_identifier, "body": body}


def test_each_outbound_message_is_logged_with_its_fields(caplog):
    outbound_message = {
        "channel": "email",
        "id": "refund-reply-m-1",
        "to": "ada@example.org",
        "body": "Thanks for writing.",
    }

    with caplog.at_level(logging.INFO):
        response = outbound_sender.handler(
            {"Records": [sqs_record("s-1", json.dumps(outbound_message))]}, None
        )

    assert response == {"batchItemFailures": []}
    logged_text = "\n".join(caplog.messages)
    assert "Outbound message channel=email id=refund-reply-m-1" in logged_text
    assert "to=ada@example.org" in logged_text
    assert "body=Thanks for writing." in logged_text


def test_unreadable_messages_are_reported_individually_and_the_rest_are_logged(caplog):
    batch = {
        "Records": [
            sqs_record("s-1", "not json"),
            sqs_record("s-2", "[1]"),
            sqs_record("s-3", '{"channel": "email", "id": "x", "to": "a", "body": "b"}'),
        ]
    }

    with caplog.at_level(logging.INFO):
        response = outbound_sender.handler(batch, None)

    assert response == {
        "batchItemFailures": [{"itemIdentifier": "s-1"}, {"itemIdentifier": "s-2"}]
    }
    assert "Outbound message channel=email id=x" in "\n".join(caplog.messages)


def test_an_event_without_records_is_a_no_op():
    assert outbound_sender.handler({}, None) == {"batchItemFailures": []}
