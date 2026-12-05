"""分派落地：会员经理 + 招商顾问为责任人，运营主管抄送；缺失时打标不丢单。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from tests.support import list_events, list_tasks


def test_task_assigned_to_member_manager_and_leasing_consultant(seed, generator, factory):
    supervisor, manager, consultant = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    seed.site_settings(ops_supervisor_id=supervisor)
    tenant = seed.tenant(member_manager_id=manager, leasing_consultant_id=consultant)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    generator.run()

    task = list_tasks(factory)[0]
    assert task.assignee_member_manager_id == manager
    assert task.assignee_leasing_consultant_id == consultant
    assert task.cc_ops_supervisor_id == supervisor
    assert task.assignment_incomplete is False


def test_consultant_falls_back_to_site_default(seed, generator, factory):
    site_consultant = uuid.uuid4()
    seed.site_settings(
        ops_supervisor_id=uuid.uuid4(), default_leasing_consultant_id=site_consultant
    )
    tenant = seed.tenant(leasing_consultant_id=None)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    generator.run()

    task = list_tasks(factory)[0]
    assert task.assignee_leasing_consultant_id == site_consultant
    assert task.assignment_incomplete is False


def test_missing_manager_flags_incomplete_but_creates_task(seed, generator, factory):
    tenant = seed.tenant(member_manager_id=None)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = generator.run()

    assert summary.tasks_created == 1
    assert summary.assignment_incomplete == 1
    task = list_tasks(factory)[0]
    assert task.assignee_member_manager_id is None
    assert task.assignment_incomplete is True
    payload = list_events(factory)[0].payload
    assert payload["metadata"]["assignment_incomplete"] is True


def test_no_site_settings_still_creates_task(seed, generator, factory):
    tenant = seed.tenant(leasing_consultant_id=None)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = generator.run()

    assert summary.tasks_created == 1
    task = list_tasks(factory)[0]
    assert task.assignee_leasing_consultant_id is None
    assert task.cc_ops_supervisor_id is None
    assert task.assignment_incomplete is True


def test_missing_supervisor_does_not_block(seed, generator, factory):
    tenant = seed.tenant()
    seed.site_settings(ops_supervisor_id=None)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    summary = generator.run()

    assert summary.tasks_created == 1
    assert summary.assignment_incomplete == 0
    assert list_tasks(factory)[0].assignment_incomplete is False


def test_snapshot_records_assignment_sources(seed, generator, factory):
    site_consultant = uuid.uuid4()
    seed.site_settings(default_leasing_consultant_id=site_consultant)
    tenant = seed.tenant(leasing_consultant_id=None)
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    generator.run()

    snapshot = list_tasks(factory)[0].snapshot
    assert snapshot["assignment"]["sources"]["leasing_consultant"] == "site.default_leasing_consultant_id"
    assert snapshot["tenant_name"] == tenant.name
    assert snapshot["monthly_rent_cents"] == 886600
