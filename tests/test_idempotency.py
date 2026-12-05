"""验收 2：重复运行不产生重复待办。"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import OutboxEvent, RenewalTask
from app.db.models import Lease
from tests.support import list_events, list_tasks


def _count(factory, model) -> int:
    with factory() as session:
        return session.execute(select(func.count()).select_from(model)).scalar_one()


def test_second_run_same_day_creates_no_duplicate(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    first = generator.run()
    second = generator.run()

    assert first.tasks_created == 1
    assert second.tasks_created == 0
    assert second.duplicates == 1
    assert len(list_tasks(factory)) == 1
    assert _count(factory, OutboxEvent) == 1


def test_third_run_still_no_duplicate(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    for _ in range(3):
        generator.run()

    assert len(list_tasks(factory)) == 1
    assert _count(factory, OutboxEvent) == 1


def test_catch_up_window_rerun_does_not_duplicate(seed, make_generator, clock, factory):
    """第二天再跑（补跑窗口内命中同一到期日）也只保留一条。"""
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator = make_generator(catch_up_days=3)

    first = generator.run()
    clock.advance(days=1)
    second = generator.run()

    assert first.tasks_created == 1
    assert second.tasks_created == 0
    assert second.duplicates == 1
    assert len(list_tasks(factory)) == 1


def test_unique_constraint_blocks_direct_duplicate_insert(seed, generator, factory):
    tenant = seed.tenant()
    lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()
    task = list_tasks(factory)[0]

    with factory() as session:
        session.add(
            RenewalTask(
                org_id=task.org_id,
                site_id=task.site_id,
                lease_id=lease.id,
                tenant_id=tenant.id,
                node_code="D60",
                due_on=date(2026, 4, 1),
                business_date=date(2026, 3, 2),
                status="pending",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_duplicate_counted_per_node(seed, generator, clock, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()
    clock.advance(days=30)
    generator.run()
    clock.advance(days=0)  # 同日再跑

    duplicate_run = generator.run()

    assert duplicate_run.tasks_created == 0
    # 同日再跑：当天窗口只有 D30，D60 的唯一键不在本次扫描范围内
    assert duplicate_run.duplicates == 1
    assert len(list_tasks(factory)) == 2


def test_outbox_dedupe_key_is_lease_and_node(seed, generator, factory):
    tenant = seed.tenant()
    lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    event = list_events(factory)[0]
    assert event.dedupe_key == f"renewal:{lease.id}:D60"
    assert isinstance(event.id, uuid.UUID)
