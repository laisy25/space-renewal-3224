"""运行锁：同一时刻只跑一个生成任务，锁一定释放。"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.db.models import RenewalRun
from app.domain.locks import PostgresAdvisoryLock
from tests.support import list_tasks, latest_run


def _run_count(factory) -> int:
    with factory() as session:
        return session.execute(select(func.count()).select_from(RenewalRun)).scalar_one()


def test_run_skipped_when_advisory_lock_held(seed, generator, settings, engine, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    lock = PostgresAdvisoryLock(engine, settings.lock_key)
    assert lock.acquire() is True
    try:
        summary = generator.run()
    finally:
        lock.release()

    assert summary.status == "skipped_locked"
    assert summary.tasks_created == 0
    assert list_tasks(factory) == []
    assert latest_run(factory) is None


def test_lock_released_after_run(seed, generator, settings, engine, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    lock = PostgresAdvisoryLock(engine, settings.lock_key)
    assert lock.acquire() is True
    lock.release()
    assert _run_count(factory) == 1


def test_second_run_after_release_succeeds(seed, generator, settings, engine, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    summary = generator.run()

    assert summary.status == "succeeded"
    assert summary.duplicates == 1
