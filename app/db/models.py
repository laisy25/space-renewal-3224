"""续约任务的数据模型。

金额一律以「分」存整数（monthly_rent_cents / deposit_cents），不出现浮点金额。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import AuditMixin, Base, OrgScopeMixin, UUIDPrimaryKeyMixin

JSONType = JSON().with_variant(JSONB(), "postgresql")

LEASE_STATUSES = ("active", "terminated", "expired")
RENEWAL_DECISIONS = ("undecided", "renewed", "declined")
TENANT_STATUSES = ("active", "suspended", "archived")
TASK_STATUSES = ("pending", "acknowledged", "done", "cancelled")
NODE_CODES = ("D60", "D30")
OUTBOX_STATUSES = ("pending", "sending", "sent", "failed", "dead")
RUN_TRIGGERS = ("scheduled", "manual", "catch_up")
RUN_STATUSES = ("running", "succeeded", "failed", "skipped_locked", "dry_run")


class Tenant(UUIDPrimaryKeyMixin, OrgScopeMixin, AuditMixin, Base):
    """会员企业。姓名/联系人都用虚构测试数据，不落真实个人信息。"""

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'suspended', 'archived')", name="ck_tenants_status"
        ),
        Index("ix_tenants_org_site_name", "org_id", "site_id", "name"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    member_manager_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    leasing_consultant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    industry_code: Mapped[str | None] = mapped_column(String(32), nullable=True)

    leases: Mapped[list[Lease]] = relationship(back_populates="tenant")


class SiteSettings(UUIDPrimaryKeyMixin, OrgScopeMixin, AuditMixin, Base):
    """站点级默认分派规则：运营主管（抄送）与兜底招商顾问。"""

    __tablename__ = "site_settings"
    __table_args__ = (
        UniqueConstraint("org_id", "site_id", name="uq_site_settings_org_site"),
    )

    ops_supervisor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    default_leasing_consultant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    renewal_notice_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)


class Lease(UUIDPrimaryKeyMixin, OrgScopeMixin, AuditMixin, Base):
    """租约。ends_on 为最后一个日历日（含当日）。"""

    __tablename__ = "leases"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'terminated', 'expired')", name="ck_leases_status"),
        CheckConstraint(
            "renewal_decision IN ('undecided', 'renewed', 'declined')",
            name="ck_leases_renewal_decision",
        ),
        CheckConstraint("ends_on > starts_on", name="ck_leases_date_order"),
        CheckConstraint("monthly_rent_cents >= 0", name="ck_leases_rent_non_negative"),
        UniqueConstraint("org_id", "contract_no", name="uq_leases_org_contract"),
        Index("ix_leases_ends_on_status", "ends_on", "status"),
        Index("ix_leases_tenant", "tenant_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    contract_no: Mapped[str] = mapped_column(String(64), nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    renewal_decision: Mapped[str] = mapped_column(
        String(16), nullable=False, default="undecided"
    )
    renewal_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    renewed_into_lease_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("leases.id", ondelete="SET NULL"), nullable=True
    )
    monthly_rent_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deposit_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="CNY")

    tenant: Mapped[Tenant] = relationship(back_populates="leases")

    @property
    def is_renewal_settled(self) -> bool:
        return self.renewal_decision in {"renewed", "declined"} or self.renewed_into_lease_id is not None


class RenewalTask(UUIDPrimaryKeyMixin, OrgScopeMixin, AuditMixin, Base):
    """续约待办。唯一键 (lease_id, node_code) 是幂等的最终保障。"""

    __tablename__ = "renewal_tasks"
    __table_args__ = (
        UniqueConstraint("lease_id", "node_code", name="uq_renewal_task_lease_node"),
        CheckConstraint("node_code IN ('D60', 'D30')", name="ck_renewal_tasks_node_code"),
        CheckConstraint(
            "status IN ('pending', 'acknowledged', 'done', 'cancelled')",
            name="ck_renewal_tasks_status",
        ),
        Index("ix_renewal_tasks_org_due", "org_id", "due_on"),
        Index("ix_renewal_tasks_assignee", "assignee_member_manager_id", "status"),
        Index("ix_renewal_tasks_tenant", "tenant_id"),
    )

    lease_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("leases.id", ondelete="RESTRICT"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    node_code: Mapped[str] = mapped_column(String(8), nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    assignee_member_manager_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    assignee_leasing_consultant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    cc_ops_supervisor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    assignment_incomplete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)


class OutboxEvent(UUIDPrimaryKeyMixin, AuditMixin, Base):
    """事务性发件箱：任务与事件同事务写入，异步投递到 SOP 引擎。"""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_outbox_events_dedupe_key"),
        CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed', 'dead')",
            name="ck_outbox_events_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
        Index("ix_outbox_events_status_due", "status", "next_attempt_at"),
    )

    aggregate_type: Mapped[str] = mapped_column(String(40), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class RenewalRun(UUIDPrimaryKeyMixin, AuditMixin, Base):
    """一次生成运行的审计记录，供驾驶舱与排障使用。"""

    __tablename__ = "renewal_runs"
    __table_args__ = (
        CheckConstraint(
            "trigger IN ('scheduled', 'manual', 'catch_up')", name="ck_renewal_runs_trigger"
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'skipped_locked', 'dry_run')",
            name="ck_renewal_runs_status",
        ),
        Index("ix_renewal_runs_business_date", "business_date"),
    )

    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    leases_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tasks_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ineligible: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outbox_written: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assignment_incomplete: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skip_reasons: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
