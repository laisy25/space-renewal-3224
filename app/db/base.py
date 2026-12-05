"""SQLAlchemy 2 声明式基类与统一业务列。

统一约定：id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at。
软删除只用 deleted_at，不做物理删除；查询默认过滤 deleted_at IS NULL。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Uuid, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )


class OrgScopeMixin:
    """多租户隔离的两个维度：组织与站点。"""

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)


class AuditMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(
        String(64), nullable=False, default="system", server_default=text("'system'")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def soft_delete(self, *, at: datetime | None = None, actor: str = "system") -> None:
        self.deleted_at = at or datetime.now(timezone.utc)
        self.created_by = self.created_by or actor

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
