"""数据模型约束：统一列、软删除、唯一键、检查约束、金额整数分。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import Integer, inspect
from sqlalchemy.exc import IntegrityError

from app.db.models import Lease, OutboxEvent, RenewalTask, Tenant
from tests.support import list_tasks

UNIFIED_COLUMNS = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}


def test_business_tables_have_unified_columns(engine):
    inspector = inspect(engine)
    for table in ("tenants", "site_settings", "leases", "renewal_tasks"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert UNIFIED_COLUMNS <= columns, f"{table} 缺少统一列: {UNIFIED_COLUMNS - columns}"


def test_audit_only_tables_have_timestamps(engine):
    inspector = inspect(engine)
    for table in ("outbox_events", "renewal_runs"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert {"id", "created_at", "created_by", "updated_at", "deleted_at"} <= columns


def test_soft_delete_sets_deleted_at(seed, factory):
    tenant = seed.tenant()
    with factory() as session, session.begin():
        row = session.get(Tenant, tenant.id)
        assert row.is_deleted is False
        row.soft_delete(actor="ops@example.test")
        session.flush()
        assert row.deleted_at is not None
        assert row.is_deleted is True


def test_lease_rejects_invalid_date_order(seed, factory):
    tenant = seed.tenant()
    with factory() as session:
        session.add(
            Lease(
                org_id=tenant.org_id,
                site_id=tenant.site_id,
                tenant_id=tenant.id,
                contract_no="L-BAD-1",
                starts_on=date(2026, 5, 1),
                ends_on=date(2026, 5, 1),
                monthly_rent_cents=1000,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_lease_rejects_unknown_renewal_decision(seed, factory):
    tenant = seed.tenant()
    with factory() as session:
        session.add(
            Lease(
                org_id=tenant.org_id,
                site_id=tenant.site_id,
                tenant_id=tenant.id,
                contract_no="L-BAD-2",
                starts_on=date(2025, 5, 1),
                ends_on=date(2026, 5, 1),
                monthly_rent_cents=1000,
                renewal_decision="unknown",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_outbox_unique_dedupe_key(seed, factory):
    key = f"renewal:{uuid.uuid4()}:D60"
    with factory() as session:
        for _ in range(2):
            session.add(
                OutboxEvent(
                    aggregate_type="renewal_task",
                    aggregate_id=uuid.uuid4(),
                    event_type="sop.todo.create",
                    dedupe_key=key,
                    payload={"k": 1},
                )
            )
        with pytest.raises(IntegrityError):
            session.commit()


def test_renewal_task_status_check_constraint(seed, generator, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator.run()
    task = list_tasks(factory)[0]

    with factory() as session:
        session.add(
            RenewalTask(
                org_id=task.org_id,
                site_id=task.site_id,
                lease_id=task.lease_id,
                tenant_id=task.tenant_id,
                node_code="D30",
                due_on=date(2026, 4, 24),
                business_date=date(2026, 3, 2),
                status="bogus",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_money_columns_are_integer():
    assert isinstance(Lease.__table__.c.monthly_rent_cents.type, Integer)
    assert isinstance(Lease.__table__.c.deposit_cents.type, Integer)
