"""窗口策略与分派规则：纯函数，不依赖数据库。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from app.db.models import Lease, SiteSettings, Tenant
from app.domain.policy import (
    DEFAULT_NODES,
    NODES_BY_CODE,
    SKIP_REASON_LABELS,
    evaluate_lease,
    format_cents,
    resolve_assignment,
    task_due_on,
)

BUSINESS_DATE = date(2026, 3, 2)


def _lease(**overrides) -> Lease:
    values = {
        "id": uuid.uuid4(),
        "org_id": uuid.uuid4(),
        "site_id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "contract_no": "L-2026-0001",
        "starts_on": date(2025, 5, 1),
        "ends_on": date(2026, 5, 1),
        "status": "active",
        "renewal_decision": "undecided",
        "renewed_into_lease_id": None,
        "monthly_rent_cents": 886600,
    }
    values.update(overrides)
    return Lease(**values)


def _tenant(**overrides) -> Tenant:
    values = {
        "id": uuid.uuid4(),
        "org_id": uuid.uuid4(),
        "site_id": uuid.uuid4(),
        "name": "星桥贸易（虚构）",
        "status": "active",
        "member_manager_id": uuid.uuid4(),
        "leasing_consultant_id": uuid.uuid4(),
    }
    values.update(overrides)
    return Tenant(**values)


def test_default_nodes():
    assert [node.code for node in DEFAULT_NODES] == ["D60", "D30"]
    assert [node.days for node in DEFAULT_NODES] == [60, 30]
    assert NODES_BY_CODE["D60"].follow_up_days == 30
    assert NODES_BY_CODE["D30"].follow_up_days == 7
    assert NODES_BY_CODE["D60"].priority == "high"
    assert NODES_BY_CODE["D30"].priority == "urgent"


def test_task_due_on():
    ends_on = date(2026, 5, 1)
    assert task_due_on(ends_on, NODES_BY_CODE["D60"]) == date(2026, 4, 1)
    assert task_due_on(ends_on, NODES_BY_CODE["D30"]) == date(2026, 4, 24)


def test_evaluate_allows_active_lease():
    result = evaluate_lease(_lease(), _tenant(), business_date=BUSINESS_DATE)
    assert result.eligible is True
    assert result.reasons == ()


def test_evaluate_reports_every_reason():
    lease = _lease(status="terminated", renewal_decision="renewed", renewed_into_lease_id=uuid.uuid4())
    tenant = _tenant(status="suspended")
    result = evaluate_lease(lease, tenant, business_date=BUSINESS_DATE)
    assert result.eligible is False
    assert "lease_not_active" in result.reasons
    assert "renewal_renewed" in result.reasons
    assert "successor_lease" in result.reasons
    assert "tenant_inactive" in result.reasons


def test_evaluate_expired_lease():
    result = evaluate_lease(
        _lease(ends_on=date(2026, 2, 1)), _tenant(), business_date=BUSINESS_DATE
    )
    assert "lease_expired" in result.reasons


def test_evaluate_declined_and_soft_deleted():
    declined = evaluate_lease(
        _lease(renewal_decision="declined"), _tenant(), business_date=BUSINESS_DATE
    )
    deleted_lease = _lease(deleted_at=datetime.now(timezone.utc))
    soft_deleted = evaluate_lease(deleted_lease, _tenant(), business_date=BUSINESS_DATE)
    deleted_tenant = evaluate_lease(
        _lease(),
        _tenant(deleted_at=datetime.now(timezone.utc)),
        business_date=BUSINESS_DATE,
    )
    assert "renewal_declined" in declined.reasons
    assert "lease_deleted" in soft_deleted.reasons
    assert "tenant_deleted" in deleted_tenant.reasons


def test_evaluate_missing_tenant():
    result = evaluate_lease(_lease(), None, business_date=BUSINESS_DATE)
    assert "tenant_missing" in result.reasons


def test_resolve_assignment_prefers_tenant_fields():
    tenant = _tenant()
    site = SiteSettings(
        org_id=tenant.org_id,
        site_id=tenant.site_id,
        ops_supervisor_id=uuid.uuid4(),
        default_leasing_consultant_id=uuid.uuid4(),
    )

    assignment = resolve_assignment(tenant, site)

    assert assignment.member_manager_id == tenant.member_manager_id
    assert assignment.leasing_consultant_id == tenant.leasing_consultant_id
    assert assignment.ops_supervisor_id == site.ops_supervisor_id
    assert assignment.sources["leasing_consultant"] == "tenant.leasing_consultant_id"
    assert assignment.incomplete is False


def test_resolve_assignment_falls_back_to_site_consultant():
    tenant = _tenant(leasing_consultant_id=None)
    site = SiteSettings(
        org_id=tenant.org_id,
        site_id=tenant.site_id,
        ops_supervisor_id=uuid.uuid4(),
        default_leasing_consultant_id=uuid.uuid4(),
    )

    assignment = resolve_assignment(tenant, site)

    assert assignment.leasing_consultant_id == site.default_leasing_consultant_id
    assert assignment.sources["leasing_consultant"] == "site.default_leasing_consultant_id"


def test_assignment_incomplete_only_for_owners():
    tenant = _tenant(member_manager_id=None)
    site = SiteSettings(org_id=tenant.org_id, site_id=tenant.site_id, ops_supervisor_id=None)
    assignment = resolve_assignment(tenant, site)
    assert assignment.incomplete is True
    assert "member_manager" in assignment.missing_roles
    assert "ops_supervisor" in assignment.missing_roles

    only_cc_missing = resolve_assignment(_tenant(), None)
    assert only_cc_missing.ops_supervisor_id is None
    assert only_cc_missing.incomplete is False


def test_format_cents():
    assert format_cents(0) == "¥0.00"
    assert format_cents(99) == "¥0.99"
    assert format_cents(886600) == "¥8,866.00"
    assert format_cents(123456789) == "¥1,234,567.89"
    assert format_cents(-150) == "-¥1.50"
    assert format_cents(None) == "-"


def test_skip_reason_labels_cover_codes():
    expected = {
        "lease_missing",
        "lease_deleted",
        "lease_not_active",
        "lease_expired",
        "renewal_renewed",
        "renewal_declined",
        "successor_lease",
        "tenant_missing",
        "tenant_deleted",
        "tenant_inactive",
    }
    assert expected <= set(SKIP_REASON_LABELS)
    assert all(SKIP_REASON_LABELS.values())
