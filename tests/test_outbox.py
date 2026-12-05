"""发件箱：同事务写入、契约字段、投递成功/重试/死信/幂等。"""
from __future__ import annotations

from datetime import date, datetime, timezone, timedelta

from sqlalchemy import select

from app.db.models import OutboxEvent
from app.domain.policy import format_cents
from tests.support import list_events, list_tasks, make_settings


def _seed_and_run(seed, generator, *, supervisor=None, default_consultant=None):
    site = seed.site_settings(
        ops_supervisor_id=supervisor, default_leasing_consultant_id=default_consultant
    )
    tenant = seed.tenant()
    lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()
    return site, tenant, lease


def _event(factory) -> OutboxEvent:
    events = list_events(factory)
    assert len(events) == 1
    return events[0]


def _reload(factory, event_id) -> OutboxEvent:
    with factory() as session:
        return session.get(OutboxEvent, event_id)


def test_outbox_event_written_in_same_transaction(seed, generator, factory):
    import uuid

    supervisor, manager = uuid.uuid4(), uuid.uuid4()
    _, tenant, lease = _seed_and_run(
        seed, generator, supervisor=supervisor, default_consultant=None
    )
    task = list_tasks(factory)[0]
    event = _event(factory)

    assert event.aggregate_type == "renewal_task"
    assert event.aggregate_id == task.id
    assert event.event_type == "sop.todo.create"
    assert event.status == "pending"
    assert event.payload["todo_id"] == str(task.id)
    assert event.dedupe_key == f"renewal:{lease.id}:D60"


def test_outbox_payload_contract(seed, generator, factory):
    import uuid

    supervisor, consultant = uuid.uuid4(), uuid.uuid4()
    _, tenant, lease = _seed_and_run(
        seed, generator, supervisor=supervisor, default_consultant=consultant
    )
    payload = _event(factory).payload

    assert payload["schema_version"] == "1.0"
    assert payload["source_system"] == "space-platform"
    assert payload["event_type"] == "sop.todo.create"
    assert payload["idempotency_key"] == f"renewal:{lease.id}:D60"
    assert payload["priority"] == "high"
    assert payload["status"] == "pending"
    assert payload["due_on"] == "2026-04-01"
    assert payload["org_id"] == str(lease.org_id)
    assert payload["site_id"] == str(lease.site_id)
    assert {item["role"] for item in payload["assignees"]} == {
        "member_manager",
        "leasing_consultant",
    }
    assert payload["cc"] == [{"role": "ops_supervisor", "staff_id": str(supervisor)}]
    assert payload["metadata"]["contract_no"] == lease.contract_no
    assert payload["metadata"]["ends_on"] == "2026-05-01"
    assert payload["metadata"]["node_code"] == "D60"
    assert payload["metadata"]["assignment_incomplete"] is False
    assert payload["links"]["lease"] == f"/leases/{lease.id}"


def test_money_is_integer_cents(seed, generator, factory):
    _, _, lease = _seed_and_run(seed, generator)
    payload = _event(factory).payload

    assert payload["metadata"]["monthly_rent_cents"] == 886600
    assert payload["metadata"]["currency"] == "CNY"
    assert isinstance(payload["metadata"]["monthly_rent_cents"], int)
    assert format_cents(886600) == "¥8,866.00"
    assert "8,866.00" in payload["description"]


def test_dispatch_marks_event_sent(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)

    result = dispatcher.dispatch_batch()

    assert result.sent == 1
    assert result.retried == 0
    assert result.dead == 0
    reloaded = _reload(factory, event.id)
    assert reloaded.status == "sent"
    assert reloaded.sent_at is not None
    assert reloaded.attempts == 1
    assert len(stub.requests) == 1
    assert stub.requests[0]["path"] == "/internal/todos"


def test_dispatch_sends_idempotency_key(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)

    dispatcher.dispatch_batch()

    request = stub.requests[0]
    assert request["key"] == event.dedupe_key
    assert request["payload"]["idempotency_key"] == event.dedupe_key
    assert request["source_system"] == "space-platform"


def test_dispatch_retries_on_5xx(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    stub.script(500)

    result = dispatcher.dispatch_batch()

    assert result.sent == 0
    assert result.retried == 1
    reloaded = _reload(factory, event.id)
    assert reloaded.status == "pending"
    assert reloaded.attempts == 1
    assert reloaded.last_error.startswith("HTTP 500")
    assert reloaded.next_attempt_at is not None
    delta = (reloaded.next_attempt_at - reloaded.created_at).total_seconds()
    assert 30 <= delta <= 45


def test_dispatch_dead_letters_after_max_attempts(seed, generator, factory, make_dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    strict = make_settings(
        OUTBOX_MAX_ATTEMPTS=2,
        OUTBOX_BACKOFF_BASE_SECONDS=10,
        OUTBOX_BACKOFF_MAX_SECONDS=60,
    )
    dispatcher = make_dispatcher(effective_settings=strict, client=stub.client())
    stub.script(500, 500)

    first = dispatcher.dispatch_batch()
    assert first.retried == 1
    # 走到下一次重试时间
    with factory() as session, session.begin():
        row = session.get(OutboxEvent, event.id)
        row.next_attempt_at = row.next_attempt_at - timedelta(seconds=60)

    second = dispatcher.dispatch_batch()

    assert second.dead == 1
    reloaded = _reload(factory, event.id)
    assert reloaded.status == "dead"
    assert reloaded.attempts == 2


def test_dispatch_treats_409_as_already_delivered(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    stub.script(409)

    result = dispatcher.dispatch_batch()

    assert result.sent == 1
    assert _reload(factory, event.id).status == "sent"


def test_dispatch_dead_on_4xx(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    stub.script(422)

    result = dispatcher.dispatch_batch()

    assert result.dead == 1
    reloaded = _reload(factory, event.id)
    assert reloaded.status == "dead"
    assert "422" in reloaded.last_error


def test_dispatch_skips_events_not_due(seed, generator, factory, dispatcher):
    _seed_and_run(seed, generator)
    event = _event(factory)
    with factory() as session, session.begin():
        row = session.get(OutboxEvent, event.id)
        row.next_attempt_at = row.created_at + timedelta(hours=2)

    result = dispatcher.dispatch_batch()

    assert result.sent == 0
    assert _reload(factory, event.id).status == "pending"


def test_stale_sending_event_is_recovered(seed, generator, factory, dispatcher, clock):
    _seed_and_run(seed, generator)
    event = _event(factory)
    with factory() as session, session.begin():
        row = session.get(OutboxEvent, event.id)
        row.status = "sending"
        row.claimed_at = clock.now() - timedelta(seconds=900)

    result = dispatcher.dispatch_batch()

    assert result.stale_recovered == 1
    assert result.sent == 1
    assert _reload(factory, event.id).status == "sent"


def test_dispatch_network_error_retries(seed, generator, factory, dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    stub.script("network")

    result = dispatcher.dispatch_batch()

    assert result.retried == 1
    reloaded = _reload(factory, event.id)
    assert reloaded.status == "pending"
    assert "ConnectError" in reloaded.last_error


def test_successful_dispatch_is_idempotent_on_replay(seed, generator, factory, make_dispatcher, stub):
    _seed_and_run(seed, generator)
    event = _event(factory)
    client = stub.client()
    dispatcher = make_dispatcher(client=client)
    dispatcher.dispatch_batch()
    # 模拟重复投递同一事件：桩按 Idempotency-Key 返回 duplicate
    with factory() as session, session.begin():
        row = session.get(OutboxEvent, event.id)
        row.status = "pending"
        row.sent_at = None
        row.next_attempt_at = None

    result = dispatcher.dispatch_batch()

    assert result.sent == 1
    assert stub.requests[-1]["key"] == event.dedupe_key
    assert len(stub.delivered) == 1
    client.close()
