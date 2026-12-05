"""测试支撑：配置构造、数据播种、SOP 接口桩、常用查询。"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.core.config import Settings, load_settings
from app.db.models import Lease, OutboxEvent, RenewalRun, RenewalTask, SiteSettings, Tenant

TOKEN = "test-internal-token-0123456789abcdef"
TIMEZONE = "Asia/Shanghai"

_UNSET = object()


def make_settings(**overrides: Any) -> Settings:
    """用显式环境变量构造配置，不让宿主机环境影响测试结果。"""
    env = {
        "APP_ENV": "test",
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "INTERNAL_API_TOKEN": TOKEN,
        "RENEWAL_TIMEZONE": TIMEZONE,
        "RENEWAL_RUN_AT_LOCAL": "02:10",
        "RENEWAL_CATCH_UP_DAYS": "0",
        "RENEWAL_LEASE_BATCH_SIZE": "50",
        "RENEWAL_BACKFILL_WINDOW_DAYS": "7",
        "RENEWAL_LOCK_KEY": "7310045111",
        "OUTBOX_BATCH_SIZE": "50",
        "OUTBOX_MAX_ATTEMPTS": "3",
        "OUTBOX_BACKOFF_BASE_SECONDS": "30",
        "OUTBOX_BACKOFF_MAX_SECONDS": "600",
        "SOP_BASE_URL": "http://sop.test",
        "SOP_TODO_PATH": "/internal/todos",
        "SOP_API_TOKEN": "test-sop-token",
        "SOP_SOURCE_SYSTEM": "space-platform",
        "LOG_LEVEL": "WARNING",
        "LOG_FORMAT": "json",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return load_settings(env)


@dataclass
class Seeder:
    """播种虚构数据：同一个组织/站点，租户与租约按需创建。"""

    factory: Any
    org_id: uuid.UUID = field(default_factory=uuid.uuid4)
    site_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def site_settings(
        self,
        *,
        ops_supervisor_id: uuid.UUID | None = None,
        default_leasing_consultant_id: uuid.UUID | None = None,
        org_id: uuid.UUID | None = None,
        site_id: uuid.UUID | None = None,
    ) -> SiteSettings:
        row = SiteSettings(
            org_id=org_id or self.org_id,
            site_id=site_id or self.site_id,
            ops_supervisor_id=ops_supervisor_id,
            default_leasing_consultant_id=default_leasing_consultant_id,
        )
        with self.factory() as session, session.begin():
            session.add(row)
        return row

    def tenant(
        self,
        name: str = "星桥贸易（虚构）",
        *,
        status: str = "active",
        member_manager_id: uuid.UUID | None | object = _UNSET,
        leasing_consultant_id: uuid.UUID | None | object = _UNSET,
        deleted: bool = False,
        org_id: uuid.UUID | None = None,
        site_id: uuid.UUID | None = None,
    ) -> Tenant:
        manager = uuid.uuid4() if member_manager_id is _UNSET else member_manager_id
        consultant = uuid.uuid4() if leasing_consultant_id is _UNSET else leasing_consultant_id
        row = Tenant(
            org_id=org_id or self.org_id,
            site_id=site_id or self.site_id,
            name=name,
            status=status,
            member_manager_id=manager,
            leasing_consultant_id=consultant,
        )
        if deleted:
            from datetime import datetime, timezone

            row.deleted_at = datetime.now(timezone.utc)
        with self.factory() as session, session.begin():
            session.add(row)
        return row

    def lease(
        self,
        tenant: Tenant,
        *,
        ends_on: date,
        status: str = "active",
        renewal_decision: str = "undecided",
        renewed_into_lease_id: uuid.UUID | None = None,
        monthly_rent_cents: int = 886600,
        contract_no: str | None = None,
        deleted: bool = False,
        org_id: uuid.UUID | None = None,
        site_id: uuid.UUID | None = None,
    ) -> Lease:
        row = Lease(
            org_id=org_id or tenant.org_id,
            site_id=site_id or tenant.site_id,
            tenant_id=tenant.id,
            contract_no=contract_no or f"L-2026-{uuid.uuid4().hex[:8].upper()}",
            starts_on=ends_on - timedelta(days=365),
            ends_on=ends_on,
            status=status,
            renewal_decision=renewal_decision,
            renewed_into_lease_id=renewed_into_lease_id,
            monthly_rent_cents=monthly_rent_cents,
            deposit_cents=monthly_rent_cents * 2,
        )
        if deleted:
            from datetime import datetime, timezone

            row.deleted_at = datetime.now(timezone.utc)
        with self.factory() as session, session.begin():
            session.add(row)
        return row


def list_tasks(factory) -> list[RenewalTask]:
    with factory() as session:
        return list(
            session.execute(select(RenewalTask).order_by(RenewalTask.node_code)).scalars().all()
        )


def list_events(factory) -> list[OutboxEvent]:
    with factory() as session:
        return list(session.execute(select(OutboxEvent).order_by(OutboxEvent.created_at)).scalars().all())


def latest_run(factory) -> RenewalRun | None:
    with factory() as session:
        return session.execute(
            select(RenewalRun).order_by(RenewalRun.started_at.desc()).limit(1)
        ).scalars().first()


@dataclass
class SopStub:
    """SOP 接口桩：记录请求、按脚本返回状态码、按 Idempotency-Key 去重。"""

    requests: list[dict] = field(default_factory=list)
    scripted: list[Any] = field(default_factory=list)
    delivered: dict[str, dict] = field(default_factory=dict)

    def script(self, *codes: Any) -> None:
        self.scripted.extend(codes)

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        key = request.headers.get("Idempotency-Key")
        self.requests.append(
            {
                "key": key,
                "payload": body,
                "path": request.url.path,
                "source_system": request.headers.get("X-Source-System"),
            }
        )
        code = self.scripted.pop(0) if self.scripted else 201
        if code == "network":
            raise httpx.ConnectError("sop engine unreachable", request=request)
        if code in (409,):
            return httpx.Response(409, json={"status": "duplicate"})
        if 400 <= code < 500:
            return httpx.Response(code, json={"error": {"code": "bad_request", "message": "scripted"}})
        if code >= 500:
            return httpx.Response(code, json={"error": {"code": "server_error"}})
        if key and key in self.delivered:
            return httpx.Response(200, json={"status": "duplicate", "idempotency_key": key})
        self.delivered[key] = body
        return httpx.Response(201, json={"status": "created", "idempotency_key": key})

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler),
            base_url="http://sop.test",
            timeout=5.0,
            trust_env=False,
        )

    def payloads(self) -> list[dict]:
        return [item["payload"] for item in self.requests]
