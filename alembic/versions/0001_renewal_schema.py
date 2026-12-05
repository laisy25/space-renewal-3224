"""续约待办、发件箱与运行记录初始表结构

Revision ID: 0001_renewal_schema
Revises:
Create Date: 2026-03-02 10:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_renewal_schema"
down_revision = None
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("member_manager_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("leasing_consultant_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("industry_code", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name="ck_tenants_status"),
    )
    op.create_index("ix_tenants_org_id", "tenants", ["org_id"])
    op.create_index("ix_tenants_site_id", "tenants", ["site_id"])
    op.create_index("ix_tenants_org_site_name", "tenants", ["org_id", "site_id", "name"])

    op.create_table(
        "site_settings",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("ops_supervisor_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("default_leasing_consultant_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("renewal_notice_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "site_id", name="uq_site_settings_org_site"),
    )
    op.create_index("ix_site_settings_org_id", "site_settings", ["org_id"])
    op.create_index("ix_site_settings_site_id", "site_settings", ["site_id"])

    op.create_table(
        "leases",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("contract_no", sa.String(length=64), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("renewal_decision", sa.String(length=16), nullable=False, server_default="undecided"),
        sa.Column("renewal_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("renewed_into_lease_id", sa.Uuid(as_uuid=True), sa.ForeignKey("leases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("monthly_rent_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deposit_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="CNY"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('active', 'terminated', 'expired')", name="ck_leases_status"),
        sa.CheckConstraint("renewal_decision IN ('undecided', 'renewed', 'declined')", name="ck_leases_renewal_decision"),
        sa.CheckConstraint("ends_on > starts_on", name="ck_leases_date_order"),
        sa.CheckConstraint("monthly_rent_cents >= 0", name="ck_leases_rent_non_negative"),
        sa.UniqueConstraint("org_id", "contract_no", name="uq_leases_org_contract"),
    )
    op.create_index("ix_leases_org_id", "leases", ["org_id"])
    op.create_index("ix_leases_site_id", "leases", ["site_id"])
    op.create_index("ix_leases_tenant", "leases", ["tenant_id"])
    op.create_index("ix_leases_ends_on_status", "leases", ["ends_on", "status"])

    op.create_table(
        "renewal_tasks",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("lease_id", sa.Uuid(as_uuid=True), sa.ForeignKey("leases.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("node_code", sa.String(length=8), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("assignee_member_manager_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("assignee_leasing_consultant_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("cc_ops_supervisor_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("assignment_incomplete", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("snapshot", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("lease_id", "node_code", name="uq_renewal_task_lease_node"),
        sa.CheckConstraint("node_code IN ('D60', 'D30')", name="ck_renewal_tasks_node_code"),
        sa.CheckConstraint(
            "status IN ('pending', 'acknowledged', 'done', 'cancelled')",
            name="ck_renewal_tasks_status",
        ),
    )
    op.create_index("ix_renewal_tasks_org_id", "renewal_tasks", ["org_id"])
    op.create_index("ix_renewal_tasks_site_id", "renewal_tasks", ["site_id"])
    op.create_index("ix_renewal_tasks_org_due", "renewal_tasks", ["org_id", "due_on"])
    op.create_index("ix_renewal_tasks_assignee", "renewal_tasks", ["assignee_member_manager_id", "status"])
    op.create_index("ix_renewal_tasks_tenant", "renewal_tasks", ["tenant_id"])

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("aggregate_type", sa.String(length=40), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("dedupe_key", name="uq_outbox_events_dedupe_key"),
        sa.CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed', 'dead')",
            name="ck_outbox_events_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
    )
    op.create_index("ix_outbox_events_status_due", "outbox_events", ["status", "next_attempt_at"])

    op.create_table(
        "renewal_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("leases_scanned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tasks_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ineligible", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("outbox_written", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("assignment_incomplete", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skip_reasons", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default=sa.text("'system'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("trigger IN ('scheduled', 'manual', 'catch_up')", name="ck_renewal_runs_trigger"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'skipped_locked', 'dry_run')",
            name="ck_renewal_runs_status",
        ),
    )
    op.create_index("ix_renewal_runs_business_date", "renewal_runs", ["business_date"])


def downgrade() -> None:
    op.drop_table("renewal_runs")
    op.drop_table("outbox_events")
    op.drop_table("renewal_tasks")
    op.drop_table("leases")
    op.drop_table("site_settings")
    op.drop_table("tenants")
