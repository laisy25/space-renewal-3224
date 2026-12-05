"""审计信息：谁生成、何时生成、运行计数与失败留痕。"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from tests.support import list_events, list_tasks, latest_run


def test_task_and_event_carry_system_actor(seed, generator, factory, clock):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    task = list_tasks(factory)[0]
    event = list_events(factory)[0]
    assert task.created_by == "system:renewal-generator"
    assert event.created_by == "system:renewal-generator"
    assert task.created_at == clock.now()
    assert event.created_at == clock.now()


def test_run_record_persists_counters(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    run = latest_run(factory)
    assert run.status == "succeeded"
    assert run.business_date == date(2026, 3, 2)
    assert run.trigger == "scheduled"
    assert run.leases_scanned == 1
    assert run.tasks_created == 1
    assert run.outbox_written == 1
    assert run.duplicates == 0
    assert run.duration_ms >= 0
    assert run.finished_at is not None


def test_failed_run_is_recorded(seed, generator, factory, monkeypatch):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    def boom(*args, **kwargs):
        raise RuntimeError("模拟数据库抖动")

    monkeypatch.setattr(generator, "_process_lease", boom)
    with pytest.raises(RuntimeError):
        generator.run()

    run = latest_run(factory)
    assert run.status == "failed"
    assert "模拟数据库抖动" in run.error


def test_skip_reasons_persisted_on_run(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1), renewal_decision="renewed")
    generator.run()

    run = latest_run(factory)
    assert run.skip_reasons == {"renewal_renewed": 1}
    assert run.ineligible == 1
