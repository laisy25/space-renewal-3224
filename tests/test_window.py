"""验收 1：到期日在 60 天后与 30 天后的租约各生成一条待办（冻结时间）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.db.models import Lease
from tests.support import list_events, list_tasks


def test_lease_expiring_in_60_days_creates_one_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))  # 业务日 2026-03-02 + 60 天

    summary = generator.run()

    assert summary.status == "succeeded"
    assert summary.leases_scanned == 1
    assert summary.tasks_created == 1
    tasks = list_tasks(factory)
    assert len(tasks) == 1
    task = tasks[0]
    assert task.node_code == "D60"
    assert task.due_on == date(2026, 4, 1)  # 到期日 - 30 天
    assert task.business_date == date(2026, 3, 2)


def test_lease_expiring_in_30_days_creates_one_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 4, 1))  # 业务日 + 30 天

    summary = generator.run()

    assert summary.tasks_created == 1
    tasks = list_tasks(factory)
    assert [task.node_code for task in tasks] == ["D30"]
    assert tasks[0].due_on == date(2026, 3, 25)  # 到期日 - 7 天


def test_both_nodes_created_for_same_lease_across_two_runs(seed, generator, clock, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    first = generator.run()
    assert first.tasks_created == 1

    clock.advance(days=30)  # 2026-04-01，恰好到期前 30 天
    second = generator.run()

    assert second.tasks_created == 1
    tasks = list_tasks(factory)
    assert [task.node_code for task in tasks] == ["D30", "D60"]
    assert len(list_events(factory)) == 2


def test_boundary_59_and_61_days_do_not_create_tasks(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 4, 30), contract_no="L-59")
    seed.lease(tenant, ends_on=date(2026, 5, 2), contract_no="L-61")

    summary = generator.run()

    assert summary.tasks_created == 0
    assert summary.leases_scanned == 0
    assert list_tasks(factory) == []


def test_expiring_today_does_not_create_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 3, 2))

    summary = generator.run()

    assert summary.tasks_created == 0
    assert list_tasks(factory) == []


def test_already_expired_lease_is_not_scanned(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 1, 15))

    summary = generator.run()

    assert summary.tasks_created == 0
    assert summary.leases_scanned == 0
    assert list_tasks(factory) == []


def test_business_date_uses_configured_timezone(seed, make_generator, clock, factory):
    """UTC 还是 3 月 1 日，上海已是 3 月 2 日：业务日期必须按 Asia/Shanghai 折算。"""
    clock.set(datetime(2026, 3, 1, 17, 30, tzinfo=timezone.utc))
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = make_generator().run()

    assert summary.business_date == date(2026, 3, 2)
    assert summary.tasks_created == 1
    assert list_tasks(factory)[0].business_date == date(2026, 3, 2)


def test_same_day_later_run_keeps_business_date(seed, generator, clock, factory):
    """上海无夏令时；跨月末的 30 天窗口按日历日计算，不受时区跳变影响。"""
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 4, 1))
    clock.advance(days=0, hours=20)

    summary = generator.run()

    assert summary.business_date == date(2026, 3, 2)
    assert summary.tasks_created == 1


def test_multiple_leases_mixed_windows(seed, generator, factory):
    tenant_a = seed.tenant("云栖智造（虚构）")
    tenant_b = seed.tenant("海隅物流（虚构）")
    seed.lease(tenant_a, ends_on=date(2026, 5, 1))
    seed.lease(tenant_b, ends_on=date(2026, 4, 1))
    seed.lease(tenant_b, ends_on=date(2026, 5, 3))  # 不在窗口

    summary = generator.run()

    assert summary.tasks_created == 2
    assert summary.leases_scanned == 2
    assert {task.node_code for task in list_tasks(factory)} == {"D60", "D30"}
