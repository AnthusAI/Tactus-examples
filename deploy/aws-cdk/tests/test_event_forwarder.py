import event_forwarder
import pytest
from botocore.exceptions import ClientError


class FakeForwardResult:
    stored = True
    completed_callback_id = "callback-1"
    callback_already_gone = False


class FakeInboxForwarder:
    def __init__(self, failing_sources=()):
        self.forwarded_events = []
        self.failing_sources = set(failing_sources)

    def forward(self, event):
        if event["source"] in self.failing_sources:
            raise RuntimeError("table unavailable")
        self.forwarded_events.append(event)
        return FakeForwardResult()


@pytest.fixture
def fake_inbox_forwarder(monkeypatch):
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    forwarder = FakeInboxForwarder()
    monkeypatch.setattr(event_forwarder, "get_inbox_forwarder", lambda: forwarder)
    return forwarder


def sqs_record(message_identifier, body, queue_arn="arn:aws:sqs:us-east-1:1:inbound"):
    return {
        "messageId": message_identifier,
        "body": body,
        "eventSource": "aws:sqs",
        "eventSourceARN": queue_arn,
    }


def test_every_sqs_record_is_forwarded_in_order_with_no_failures(fake_inbox_forwarder):
    batch = {
        "Records": [
            sqs_record("m-1", '{"source": "email", "subject": "a"}'),
            sqs_record("m-2", '{"source": "heartbeat"}'),
        ]
    }

    response = event_forwarder.handler(batch, None)

    assert response == {"batchItemFailures": []}
    assert [event["id"] for event in fake_inbox_forwarder.forwarded_events] == ["m-1", "m-2"]


def test_a_bad_record_is_reported_and_the_rest_of_a_standard_batch_still_goes(
    fake_inbox_forwarder,
):
    batch = {
        "Records": [
            sqs_record("m-1", "not json"),
            sqs_record("m-2", '{"source": "email"}'),
        ]
    }

    response = event_forwarder.handler(batch, None)

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert [event["id"] for event in fake_inbox_forwarder.forwarded_events] == ["m-2"]


def test_a_failure_in_a_fifo_batch_fails_every_later_record_to_keep_order(monkeypatch):
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    forwarder = FakeInboxForwarder(failing_sources={"email"})
    monkeypatch.setattr(event_forwarder, "get_inbox_forwarder", lambda: forwarder)
    fifo_arn = "arn:aws:sqs:us-east-1:1:inbound.fifo"
    batch = {
        "Records": [
            sqs_record("m-1", '{"source": "heartbeat"}', fifo_arn),
            sqs_record("m-2", '{"source": "email"}', fifo_arn),
            sqs_record("m-3", '{"source": "heartbeat"}', fifo_arn),
        ]
    }

    response = event_forwarder.handler(batch, None)

    assert response == {
        "batchItemFailures": [{"itemIdentifier": "m-2"}, {"itemIdentifier": "m-3"}]
    }
    assert [event["id"] for event in forwarder.forwarded_events] == ["m-1"]


def test_a_storage_failure_in_a_standard_batch_fails_only_that_record(monkeypatch):
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    forwarder = FakeInboxForwarder(failing_sources={"email"})
    monkeypatch.setattr(event_forwarder, "get_inbox_forwarder", lambda: forwarder)
    batch = {
        "Records": [
            sqs_record("m-1", '{"source": "email"}'),
            sqs_record("m-2", '{"source": "heartbeat"}'),
        ]
    }

    response = event_forwarder.handler(batch, None)

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}


def test_a_scheduled_eventbridge_event_is_forwarded_as_a_heartbeat(fake_inbox_forwarder):
    event_forwarder.handler(
        {
            "id": "eb-1",
            "source": "aws.events",
            "detail-type": "Scheduled Event",
            "time": "2030-01-01T00:00:00Z",
            "detail": {},
        },
        None,
    )

    assert fake_inbox_forwarder.forwarded_events == [
        {
            "source": "heartbeat",
            "detail_type": "Scheduled Event",
            "eventbridge_source": "aws.events",
            "eventbridge_time": "2030-01-01T00:00:00Z",
            "id": "eb-1",
        }
    ]


def test_a_failing_eventbridge_forward_raises_so_eventbridge_retries(monkeypatch):
    forwarder = FakeInboxForwarder(failing_sources={"heartbeat"})
    monkeypatch.setattr(event_forwarder, "get_inbox_forwarder", lambda: forwarder)

    with pytest.raises(RuntimeError):
        event_forwarder.handler({"id": "eb-1", "detail": {}}, None)


def test_the_forwarder_is_built_once_and_reused(monkeypatch):
    build_count = []
    monkeypatch.setattr(event_forwarder, "cached_inbox_forwarder", None)
    monkeypatch.setattr(
        event_forwarder, "build_inbox_forwarder", lambda: build_count.append(1) or object()
    )

    first = event_forwarder.get_inbox_forwarder()
    second = event_forwarder.get_inbox_forwarder()

    assert first is second
    assert len(build_count) == 1


def test_accepted_sources_are_read_from_a_comma_separated_variable(monkeypatch):
    monkeypatch.setenv("TACTUS_FORWARDER_ACCEPTED_SOURCES", " email , heartbeat ,")
    assert event_forwarder.read_comma_separated_environment_value(
        "TACTUS_FORWARDER_ACCEPTED_SOURCES"
    ) == ["email", "heartbeat"]
    monkeypatch.delenv("TACTUS_FORWARDER_ACCEPTED_SOURCES")
    assert (
        event_forwarder.read_comma_separated_environment_value("TACTUS_FORWARDER_ACCEPTED_SOURCES")
        is None
    )


class FakeLambdaClient:
    def __init__(self, error_code=None):
        self.error_code = error_code
        self.completed = []

    def send_durable_execution_callback_success(self, CallbackId, Result):
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code, "Message": "x"}}, "Send")
        self.completed.append((CallbackId, Result))


@pytest.fixture
def adapter_forwarder_parts():
    reactive_store = pytest.importorskip("tactus.adapters.aws_durable.reactive_store")
    forwarder_module = pytest.importorskip("tactus.adapters.aws_durable.reactive_forwarder")
    return reactive_store, forwarder_module


def build_adapter_forwarder(forwarder_module, store, lambda_client):
    return forwarder_module.InboxForwarder(
        store,
        forwarder_module.lambda_callback_completer(lambda_client),
        dedupe_by="id",
        accepted_sources=["email", "heartbeat"],
    )


def test_with_the_real_adapter_an_sqs_message_is_stored_and_the_idle_callback_completed(
    monkeypatch, adapter_forwarder_parts
):
    reactive_store, forwarder_module = adapter_forwarder_parts
    store = reactive_store.InMemoryReactiveStore()
    store.register_wake_callback(reactive_store.WakeCallbackRecord("callback-xyz", 1.0, None))
    lambda_client = FakeLambdaClient()
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    monkeypatch.setattr(
        event_forwarder,
        "get_inbox_forwarder",
        lambda: build_adapter_forwarder(forwarder_module, store, lambda_client),
    )

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "email", "subject": "Refund"}')]}, None
    )

    assert response == {"batchItemFailures": []}
    assert lambda_client.completed == [("callback-xyz", b'{"reason": "event"}')]
    assert store.read_wake_callback() is None
    assert store.pending_event_count() == 1


def test_with_the_real_adapter_a_gone_callback_is_not_a_failure(
    monkeypatch, adapter_forwarder_parts
):
    reactive_store, forwarder_module = adapter_forwarder_parts
    store = reactive_store.InMemoryReactiveStore()
    store.register_wake_callback(reactive_store.WakeCallbackRecord("callback-xyz", 1.0, None))
    lambda_client = FakeLambdaClient(error_code="CallbackTimeoutException")
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    monkeypatch.setattr(
        event_forwarder,
        "get_inbox_forwarder",
        lambda: build_adapter_forwarder(forwarder_module, store, lambda_client),
    )

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "email"}')]}, None
    )

    assert response == {"batchItemFailures": []}


def test_with_the_real_adapter_other_completion_errors_are_retried_by_sqs(
    monkeypatch, adapter_forwarder_parts
):
    reactive_store, forwarder_module = adapter_forwarder_parts
    store = reactive_store.InMemoryReactiveStore()
    store.register_wake_callback(reactive_store.WakeCallbackRecord("callback-xyz", 1.0, None))
    lambda_client = FakeLambdaClient(error_code="ServiceException")
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    monkeypatch.setattr(
        event_forwarder,
        "get_inbox_forwarder",
        lambda: build_adapter_forwarder(forwarder_module, store, lambda_client),
    )

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "email"}')]}, None
    )

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}


def test_with_the_real_adapter_an_undeclared_source_is_rejected_not_stored(
    monkeypatch, adapter_forwarder_parts
):
    reactive_store, forwarder_module = adapter_forwarder_parts
    store = reactive_store.InMemoryReactiveStore()
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    monkeypatch.setattr(
        event_forwarder,
        "get_inbox_forwarder",
        lambda: build_adapter_forwarder(forwarder_module, store, FakeLambdaClient()),
    )

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "webhook"}')]}, None
    )

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert store.pending_event_count() == 0


class FakeSqsClient:
    def __init__(self, failing=False):
        self.sent_messages = []
        self.failing = failing

    def send_message(self, **message_arguments):
        if self.failing:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "SendMessage")
        self.sent_messages.append(message_arguments)
        return {"MessageId": "dead-letter-1"}


def use_dead_letter_queue(monkeypatch, queue_url, failing=False):
    fake_sqs_client = FakeSqsClient(failing=failing)
    monkeypatch.setenv("TACTUS_FORWARDER_DEAD_LETTER_QUEUE_URL", queue_url)
    monkeypatch.setattr(event_forwarder, "get_sqs_client", lambda: fake_sqs_client)
    return fake_sqs_client


def test_a_malformed_message_goes_straight_to_the_dead_letter_queue(
    monkeypatch, fake_inbox_forwarder
):
    fake_sqs_client = use_dead_letter_queue(monkeypatch, "https://sqs/1/inbound-dlq")
    batch = {
        "Records": [
            sqs_record("m-1", "not json"),
            sqs_record("m-2", '{"source": "email"}'),
        ]
    }

    response = event_forwarder.handler(batch, None)

    assert response == {"batchItemFailures": []}
    assert [event["id"] for event in fake_inbox_forwarder.forwarded_events] == ["m-2"]
    [dead_lettered] = fake_sqs_client.sent_messages
    assert dead_lettered["QueueUrl"] == "https://sqs/1/inbound-dlq"
    assert dead_lettered["MessageBody"] == "not json"
    assert "not JSON" in (
        dead_lettered["MessageAttributes"]["tactus_rejection_reason"]["StringValue"]
    )
    assert dead_lettered["MessageAttributes"]["tactus_original_message_id"]["StringValue"] == "m-1"
    assert "MessageGroupId" not in dead_lettered


def test_an_undeclared_source_goes_straight_to_the_dead_letter_queue(
    monkeypatch, adapter_forwarder_parts
):
    reactive_store, forwarder_module = adapter_forwarder_parts
    store = reactive_store.InMemoryReactiveStore()
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    monkeypatch.setattr(
        event_forwarder,
        "get_inbox_forwarder",
        lambda: build_adapter_forwarder(forwarder_module, store, FakeLambdaClient()),
    )
    fake_sqs_client = use_dead_letter_queue(monkeypatch, "https://sqs/1/inbound-dlq")

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "webhook"}')]}, None
    )

    assert response == {"batchItemFailures": []}
    assert store.pending_event_count() == 0
    assert len(fake_sqs_client.sent_messages) == 1


def test_a_transient_failure_is_still_retried_and_not_dead_lettered(monkeypatch):
    monkeypatch.setenv("TACTUS_FORWARDER_DEDUPE_BY", "id")
    forwarder = FakeInboxForwarder(failing_sources={"email"})
    monkeypatch.setattr(event_forwarder, "get_inbox_forwarder", lambda: forwarder)
    fake_sqs_client = use_dead_letter_queue(monkeypatch, "https://sqs/1/inbound-dlq")

    response = event_forwarder.handler(
        {"Records": [sqs_record("m-1", '{"source": "email"}')]}, None
    )

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}
    assert fake_sqs_client.sent_messages == []


def test_a_rejected_message_is_retried_when_the_dead_letter_send_fails(
    monkeypatch, fake_inbox_forwarder
):
    use_dead_letter_queue(monkeypatch, "https://sqs/1/inbound-dlq", failing=True)

    response = event_forwarder.handler({"Records": [sqs_record("m-1", "not json")]}, None)

    assert response == {"batchItemFailures": [{"itemIdentifier": "m-1"}]}


def test_a_fifo_dead_letter_queue_keeps_the_message_group(monkeypatch, fake_inbox_forwarder):
    fake_sqs_client = use_dead_letter_queue(monkeypatch, "https://sqs/1/inbound-dlq.fifo")
    fifo_record = sqs_record("m-1", "not json", "arn:aws:sqs:us-east-1:1:inbound.fifo")
    fifo_record["attributes"] = {"MessageGroupId": "support-desk"}

    response = event_forwarder.handler({"Records": [fifo_record]}, None)

    assert response == {"batchItemFailures": []}
    [dead_lettered] = fake_sqs_client.sent_messages
    assert dead_lettered["MessageGroupId"] == "support-desk"
    assert dead_lettered["MessageDeduplicationId"] == "m-1"
