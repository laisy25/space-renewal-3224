"""验收 3：已续约 / 已确认不续约的租约不再生成待办。"""
from __future__ import annotations

from datetime import date

from app.db.models import Lease
from tests.support import list_events, list_tasks


def test_renewed_lease_creates_no_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1), renewal_decision="renewed")

    summary = generator.run()

    assert summary.tasks_created == 0
    assert summary.ineligible == 1
    assert summary.skip_reasons == {"renewal_renewed": 1}
    assert list_tasks(factory) == []
    assert list_events(factory) == []


def test_declined_renewal_creates_no_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1), renewal_decision="declined")

    summary = generator.run()

    assert summary.tasks_created == 0
    assert summary.skip_reasons == {"renewal_declined": 1}
    assert list_tasks(factory) == []


def test_successor_lease_marks_original_skipped(seed, generator, factory):
    tenant = seed.tenant()
    old_lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    successor = seed.lease(tenant, ends_on=date(2027, 5, 1), contract_no="L-NEXT")
    with factory() as session, session.begin():
        row = session.get(Lease, old_lease.id)
        row.renewed_into_lease_id = successor.id

    summary = generator.run()

    assert summary.tasks_created == 0
    assert "successor_lease" in summary.skip_reasons


def test_terminated_lease_creates_no_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1), status="terminated")

    summary = generator.run()

    assert summary.tasks_created == 0
    assert "lease_not_active" in summary.skip_reasons


def test_soft_deleted_lease_creates_no_task(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1), deleted=True)

    summary = generator.run()

    assert summary.tasks_created == 0
    assert summary.leases_scanned == 0  # 软删除租约不进扫描集合
    assert list_tasks(factory) == []


def test_inactive_tenant_creates_no_task(seed, generator, factory):
    tenant = seed.tenant(status="suspended")
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = generator.run()

    assert summary.tasks_created == 0
    assert "tenant_inactive" in summary.skip_reasons


def test_soft_deleted_tenant_creates_no_task(seed, generator, factory):
    tenant = seed.tenant(deleted=True)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = generator.run()

    assert summary.tasks_created == 0
    assert "tenant_deleted" in summary.skip_reasons


def test_lease_renewed_after_task_created_has_no_second_task(seed, generator, clock, factory):
    """D60 待办已生成后租约续约：D30 节点不再生成，已有待办保留（不撤销历史）。"""
    tenant = seed.tenant()
    lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()

    with factory() as session, session.begin():
        row = session.get(type(lease), lease.id)
        row.renewal_decision = "renewed"
    clock.advance(days=30)
    summary = generator.run()

    assert summary.tasks_created == 0
    assert len(list_tasks(factory)) == 1
    assert list_tasks(factory)[0].node_code == "D60"
