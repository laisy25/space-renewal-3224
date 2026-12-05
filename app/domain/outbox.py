"""事务性发件箱：待办落库与投递事件同事务，投递失败可重试，不丢单、不重复。

投递契约见 docs/outbox-contract.md（与 S3-SOP 对接）。
"""
from __future__ import annotations

import json
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import iso
from app.core.config import Settings
from app.core.errors import AppError
from app.db.models import Lease, OutboxEvent, RenewalTask, Tenant
from app.domain.policy import Assignment, RenewalNode, format_cents

EVENT_TODO_CREATE = "sop.todo.create"
AGGREGATE_RENEWAL_TASK = "renewal_task"
STALE_SENDING_SECONDS = 300
_MAX_ERROR_LEN = 500


class OutboxError(AppError):
    code = "outbox_error"
    http_status = 502


def dedupe_key_for(lease_id: uuid.UUID, node_code: str) -> str:
    return f"renewal:{lease_id}:{node_code}"


def build_todo_payload(
    *,
    task: RenewalTask,
    tenant: Tenant,
    lease: Lease,
    assignment: Assignment,
    node: RenewalNode,
    settings: Settings,
) -> dict:
    """SOP 待办载荷：字段名即对接口径，金额为整数分。"""
    assignees: list[dict] = []
    if assignment.member_manager_id is not None:
        assignees.append({"role": "member_manager", "staff_id": str(assignment.member_manager_id)})
    if assignment.leasing_consultant_id is not None:
        assignees.append(
            {"role": "leasing_consultant", "staff_id": str(assignment.leasing_consultant_id)}
        )
    cc: list[dict] = []
    if assignment.ops_supervisor_id is not None:
        cc.append({"role": "ops_supervisor", "staff_id": str(assignment.ops_supervisor_id)})

    return {
        "schema_version": "1.0",
        "source_system": settings.sop_source_system,
        "event_type": EVENT_TODO_CREATE,
        "todo_id": str(task.id),
        "source_key": f"renewal_task:{task.id}",
        "idempotency_key": dedupe_key_for(lease.id, node.code),
        "title": node.title(tenant_name=tenant.name, contract_no=lease.contract_no),
        "description": node.description(
            tenant_name=tenant.name,
            contract_no=lease.contract_no,
            ends_on=lease.ends_on.isoformat(),
            rent_display=format_cents(lease.monthly_rent_cents),
        ),
        "priority": node.priority,
        "status": "pending",
        "due_on": task.due_on.isoformat(),
        "org_id": str(task.org_id),
        "site_id": str(task.site_id),
        "assignees": assignees,
        "cc": cc,
        "links": {
            "lease": f"/leases/{lease.id}",
            "tenant": f"/tenants/{tenant.id}",
        },
        "metadata": {
            "lease_id": str(lease.id),
            "tenant_id": str(tenant.id),
            "tenant_name": tenant.name,
            "contract_no": lease.contract_no,
            "node_code": node.code,
            "node_days": node.days,
            "ends_on": lease.ends_on.isoformat(),
            "monthly_rent_cents": int(lease.monthly_rent_cents),
            "currency": lease.currency,
            "renewal_task_id": str(task.id),
            "assignment_incomplete": assignment.incomplete,
        },
        "created_at": iso(task.created_at),
    }


def enqueue_todo_event(
    session: Session,
    *,
    task: RenewalTask,
    tenant: Tenant,
    lease: Lease,
    assignment: Assignment,
    node: RenewalNode,
    settings: Settings,
    created_by: str,
    now: datetime,
) -> OutboxEvent:
    """在调用方事务内写一条待投递事件；提交由调用方负责。"""
    event = OutboxEvent(
        aggregate_type=AGGREGATE_RENEWAL_TASK,
        aggregate_id=task.id,
        event_type=EVENT_TODO_CREATE,
        dedupe_key=dedupe_key_for(lease.id, node.code),
        payload=build_todo_payload(
            task=task,
            tenant=tenant,
            lease=lease,
            assignment=assignment,
            node=node,
            settings=settings,
        ),
        status="pending",
        attempts=0,
        next_attempt_at=now,
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    session.add(event)
    session.flush()
    return event


@dataclass
class DispatchResult:
    sent: int = 0
    retried: int = 0
    dead: int = 0
    failed: int = 0
    stale_recovered: int = 0
    details: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "sent": self.sent,
            "retried": self.retried,
            "dead": self.dead,
            "failed": self.failed,
            "stale_recovered": self.stale_recovered,
            "details": self.details[:50],
        }


class OutboxDispatcher:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        clock,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self._factory = session_factory
        self._settings = settings
        self._clock = clock
        self._client = client

    # ---- 投递主流程 -------------------------------------------------
    def dispatch_batch(self, limit: int | None = None) -> DispatchResult:
        result = DispatchResult()
        limit = limit or self._settings.outbox_batch_size
        result.stale_recovered = self._recover_stale()
        claimed = self._claim(limit)
        if not claimed:
            return result
        client = self._client
        owned = False
        try:
            if client is None:
                client = httpx.Client(
                    base_url=self._settings.sop_base_url,
                    timeout=self._settings.sop_timeout_seconds,
                    trust_env=False,  # 平台内网直连，不走系统代理
                    headers={"Authorization": f"Bearer {self._settings.sop_api_token}"},
                )
                owned = True
            for event_id in claimed:
                self._deliver(event_id, result, client)
        finally:
            if owned:
                client.close()
        return result

    def _recover_stale(self) -> int:
        now = self._clock.now()
        cutoff = now - timedelta(seconds=STALE_SENDING_SECONDS)
        with self._factory() as session, session.begin():
            rows = session.execute(
                select(OutboxEvent).where(
                    OutboxEvent.status == "sending",
                    OutboxEvent.claimed_at.is_not(None),
                    OutboxEvent.claimed_at < cutoff,
                )
            ).scalars().all()
            for row in rows:
                row.status = "pending"
                row.claimed_at = None
                row.last_error = "投递进程中断，已回收重试"
            return len(rows)

    def _claim(self, limit: int) -> list[uuid.UUID]:
        now = self._clock.now()
        with self._factory() as session, session.begin():
            stmt = (
                select(OutboxEvent.id)
                .where(
                    OutboxEvent.status == "pending",
                    or_(
                        OutboxEvent.next_attempt_at.is_(None),
                        OutboxEvent.next_attempt_at <= now,
                    ),
                )
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            ids = list(session.execute(stmt).scalars().all())
            if ids:
                session.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.id.in_(ids), OutboxEvent.status == "pending")
                    .values(status="sending", claimed_at=now)
                )
            return ids

    def _deliver(self, event_id: uuid.UUID, result: DispatchResult, client: httpx.Client) -> None:
        with self._factory() as session:
            event = session.get(OutboxEvent, event_id)
            if event is None or event.status != "sending":
                return
            try:
                response = self._post(client, event)
            except httpx.HTTPError as exc:
                self._schedule_retry(session, event, f"{type(exc).__name__}: {exc}", result)
                session.commit()
                return
            except SQLAlchemyError:
                session.rollback()
                raise
            status_code = response.status_code
            if 200 <= status_code < 300 or status_code == 409:
                event.status = "sent"
                event.sent_at = self._clock.now()
                event.last_error = None
                event.attempts += 1
                result.sent += 1
                result.details.append({"id": str(event.id), "status": "sent", "http": status_code})
                session.commit()
                return
            if status_code in (408, 425, 429) or status_code >= 500:
                self._schedule_retry(session, event, f"HTTP {status_code}", result)
                session.commit()
                return
            event.status = "dead"
            event.attempts += 1
            event.last_error = self._clip(f"HTTP {status_code}: {response.text}")
            session.commit()
            result.dead += 1
            result.details.append({"id": str(event.id), "status": "dead", "http": status_code})

    def _schedule_retry(self, session: Session, event: OutboxEvent, error: str, result: DispatchResult) -> None:
        event.attempts += 1
        event.last_error = self._clip(error)
        if event.attempts >= self._settings.outbox_max_attempts:
            event.status = "dead"
            event.claimed_at = None
            result.dead += 1
            result.details.append({"id": str(event.id), "status": "dead", "attempts": event.attempts})
            return
        event.status = "pending"
        event.claimed_at = None
        event.next_attempt_at = self._clock.now() + timedelta(
            seconds=self._backoff_seconds(event.attempts, event.dedupe_key)
        )
        result.retried += 1
        result.details.append(
            {"id": str(event.id), "status": "retry", "attempts": event.attempts, "error": event.last_error}
        )

    def _backoff_seconds(self, attempts: int, key: str) -> int:
        base = self._settings.outbox_backoff_base_seconds
        cap = self._settings.outbox_backoff_max_seconds
        raw = min(cap, base * (2 ** max(0, attempts - 1)))
        jitter = zlib.crc32(key.encode("utf-8")) % 7
        return int(min(cap, raw + jitter))

    def _post(self, client: httpx.Client, event: OutboxEvent) -> httpx.Response:
        headers = {
            "Idempotency-Key": event.dedupe_key,
            "X-Source-System": self._settings.sop_source_system,
            "Content-Type": "application/json",
        }
        return client.post(
            self._settings.sop_todo_path,
            content=json.dumps(event.payload, ensure_ascii=False),
            headers=headers,
        )

    @staticmethod
    def _clip(text: str) -> str:
        return (text or "")[:_MAX_ERROR_LEN]
