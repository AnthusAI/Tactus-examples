import pytest

import event_mapping


def build_sqs_record(body, message_identifier="sqs-1", queue_arn="arn:aws:sqs:us-east-1:1:inbound"):
    return {
        "messageId": message_identifier,
        "body": body,
        "eventSource": "aws:sqs",
        "eventSourceARN": queue_arn,
    }


def test_sqs_body_becomes_the_event_and_the_message_id_fills_a_missing_dedupe_field():
    event = event_mapping.map_sqs_record_to_event(
        build_sqs_record('{"source": "email", "subject": "Refund please"}'), "id"
    )

    assert event == {"source": "email", "subject": "Refund please", "id": "sqs-1"}


def test_an_id_already_in_the_body_is_kept():
    event = event_mapping.map_sqs_record_to_event(
        build_sqs_record('{"source": "email", "id": "m-7"}'), "id"
    )

    assert event["id"] == "m-7"


def test_no_dedupe_field_means_nothing_is_added():
    event = event_mapping.map_sqs_record_to_event(build_sqs_record('{"source": "email"}'), None)

    assert event == {"source": "email"}


@pytest.mark.parametrize("body", ["not json", "[1, 2]", "42", None])
def test_bodies_that_are_not_json_objects_are_unmappable(body):
    with pytest.raises(event_mapping.UnmappableEventError):
        event_mapping.map_sqs_record_to_event(build_sqs_record(body), "id")


def test_eventbridge_detail_with_a_source_is_the_event():
    eventbridge_event = {
        "id": "eb-1",
        "source": "tactus.demo",
        "detail-type": "email",
        "detail": {"source": "email", "subject": "Refund", "from": "ada@example.org"},
    }

    event = event_mapping.map_eventbridge_event_to_event(eventbridge_event, "heartbeat", "id")

    assert event == {
        "source": "email",
        "subject": "Refund",
        "from": "ada@example.org",
        "id": "eb-1",
    }


def test_scheduled_eventbridge_events_become_heartbeats():
    scheduled_event = {
        "id": "eb-2",
        "source": "aws.events",
        "detail-type": "Scheduled Event",
        "time": "2030-01-01T00:00:00Z",
        "detail": {},
    }

    event = event_mapping.map_eventbridge_event_to_event(scheduled_event, "heartbeat", "id")

    assert event == {
        "source": "heartbeat",
        "detail_type": "Scheduled Event",
        "eventbridge_source": "aws.events",
        "eventbridge_time": "2030-01-01T00:00:00Z",
        "id": "eb-2",
    }


def test_eventbridge_detail_does_not_leak_into_the_input_event():
    eventbridge_event = {"id": "eb-3", "detail": {"source": "email"}}

    event_mapping.map_eventbridge_event_to_event(eventbridge_event, "heartbeat", "id")

    assert eventbridge_event == {"id": "eb-3", "detail": {"source": "email"}}


def test_sqs_batches_are_recognised_and_eventbridge_events_are_not():
    assert event_mapping.is_sqs_batch({"Records": [build_sqs_record("{}")]})
    assert not event_mapping.is_sqs_batch({"Records": []})
    assert not event_mapping.is_sqs_batch({"source": "aws.events", "detail": {}})


def test_fifo_queues_are_recognised_by_their_arn_suffix():
    assert event_mapping.is_fifo_sqs_record(build_sqs_record("{}", queue_arn="arn:x:q.fifo"))
    assert not event_mapping.is_fifo_sqs_record(build_sqs_record("{}"))
