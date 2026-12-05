"""续约待办生成器：定时/手动触发，幂等、可审计、失败不污染数据。

一次运行的关键保证：
1. 全程持有运行锁，多副本部署也只有一个生成进程；
2. 每个租约单独事务，待办与 outbox 事件同事务提交（要么都有、要么都没有）；
3. 唯一键 (lease_id, node_code) 兜底重复，重复运行只会累加 duplicates 计数；
4. 续约决定在租约行锁内复检，避免「刚标记续约又生成待办」的竞态。
"""
from __future__ import annotations

import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import Clock, iso, local_date
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.db.models import Lease, RenewalRun, RenewalTask, SiteSettings, Tenant
from app.domain.locks import build_lock
from app.domain.outbox import enqueue_todo_event
from app.domain.policy import (
    DEFAULT_NODES,
    NODES_BY_CODE,
    RenewalNode,
    evaluate_lease,
    resolve_assignment,
    task_due_on,
)

logger = get_logger("app.renewal.generator")

SYSTEM_ACTOR = "system:renewal-generator"


class GeneratorError(AppError):
    code = "generator_error"
    http_status = 500


@dataclass
class RunSummary:
    business_date: date
    trigger: str
    status: str
    run_id: str | None = None
    leases_scanned: int = 0
    tasks_created: int = 0
    duplicates: int = 0
    ineligible: int = 0
    outbox_written: int = 0
    assignment_incomplete: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    duration_ms: int = 0
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "business_date": self.business_date.isoformat(),
            "trigger": self.trigger,
            "status": self.status,
            "leases_scanned": self.leases_scanned,
            "tasks_created": self.tasks_created,
            "duplicates": self.duplicates,
            "ineligible": self.ineligible,
            "outbox_written": self.outbox_written,
            "assignment_incomplete": self.assignment_incomplete,
            "skip_reasons": dict(sorted(self.skip_reasons.items())),
            "duration_ms": self.duration_ms,
            "error": self.error,
        }


@dataclass
class _Outcome:
    kind: str  # created | duplicate | ineligible
    reason: str | None = None
    assignment_incomplete: bool = False


class RenewalTaskGenerator:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: Settings,
        clock: Clock,
        engine,
    ) -> None:
        self._factory = session_factory
        self._settings = settings
        self._clock = clock
        self._engine = engine

    # ---- 对外入口 ---------------------------------------------------
    def run(
        self,
        business_date: date | None = None,
        *,
        trigger: str = "scheduled",
        dry_run: bool = False,
        actor: str = SYSTEM_ACTOR,
    ) -> RunSummary:
        started_monotonic = time.monotonic()
        started_at = self._clock.now()
        business_day = business_date or local_date(started_at, self._settings.timezone)
        lock = build_lock(self._engine, self._settings.lock_key)
        if not lock.acquire():
            logger.warning(
                "renewal.run.locked",
                extra={"business_date": business_day.isoformat(), "trigger": trigger},
            )
            return RunSummary(
                business_date=business_day,
                trigger=trigger,
                status="skipped_locked",
                duration_ms=int((time.monotonic() - started_monotonic) * 1000),
            )
        run_id: uuid.UUID | None = None
        try:
            if not dry_run:
                run_id = uuid.uuid4()
                self._start_run(run_id, business_day, trigger, started_at, actor)
            counters: Counter[str] = Counter()
            reasons: Counter[str] = Counter()
            incomplete = 0
            try:
                for node in DEFAULT_NODES:
                    for target in self._targets(business_day, node):
                        for lease_id in self._lease_ids(target):
                            counters["scanned"] += 1
                            outcome = self._process_lease(
                                lease_id, node, business_day, run_id, actor, dry_run
                            )
                            if outcome.kind == "created":
                                counters["created"] += 1
                                counters["outbox"] += 1
                                if outcome.assignment_incomplete:
                                    incomplete += 1
                            elif outcome.kind == "duplicate":
                                counters["duplicates"] += 1
                            else:
                                counters["ineligible"] += 1
                                if outcome.reason:
                                    reasons[outcome.reason] += 1
            except Exception as exc:  # 记录后抛出，由调用方决定告警
                if run_id is not None:
                    self._finish_run(
                        run_id,
                        status="failed",
                        summary=RunSummary(
                            business_date=business_day,
                            trigger=trigger,
                            status="failed",
                            run_id=str(run_id),
                            leases_scanned=counters["scanned"],
                            tasks_created=counters["created"],
                            duplicates=counters["duplicates"],
                            ineligible=counters["ineligible"],
                            outbox_written=counters["outbox"],
                            assignment_incomplete=incomplete,
                            skip_reasons=dict(reasons),
                            duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                            error=f"{type(exc).__name__}: {exc}",
                        ),
                    )
                raise
            status = "dry_run" if dry_run else "succeeded"
            summary = RunSummary(
                business_date=business_day,
                trigger=trigger,
                status=status,
                run_id=str(run_id) if run_id else None,
                leases_scanned=counters["scanned"],
                tasks_created=counters["created"],
                duplicates=counters["duplicates"],
                ineligible=counters["ineligible"],
                outbox_written=counters["outbox"],
                assignment_incomplete=incomplete,
                skip_reasons=dict(reasons),
                duration_ms=int((time.monotonic() - started_monotonic) * 1000),
            )
            if run_id is not None:
                self._finish_run(run_id, status="succeeded", summary=summary)
            logger.info("renewal.run.finished", extra=summary.as_dict())
            return summary
        finally:
            lock.release()

    # ---- 窗口计算 ---------------------------------------------------
    def _targets(self, business_date: date, node: RenewalNode) -> list[date]:
        """主窗口 + 补跑窗口：主窗口是到期日 - 节点天数；补跑覆盖最近 N 天漏跑。"""
        targets: list[date] = []
        for offset in range(self._settings.catch_up_days + 1):
            target = business_date + timedelta(days=node.days - offset)
            if target > business_date:
                targets.append(target)
        return targets

    def _lease_ids(self, target: date):
        batch = self._settings.lease_batch_size
        last_id: uuid.UUID | None = None
        while True:
            with self._factory() as session:
                stmt = select(Lease.id).where(
                    Lease.ends_on == target, Lease.deleted_at.is_(None)
                )
                if last_id is not None:
                    stmt = stmt.where(Lease.id > last_id)
                stmt = stmt.order_by(Lease.id).limit(batch)
                ids = list(session.execute(stmt).scalars().all())
            if not ids:
                return
            for lease_id in ids:
                yield lease_id
            if len(ids) < batch:
                return
            last_id = ids[-1]

    # ---- 单条租约处理 -----------------------------------------------
    def _process_lease(
        self,
        lease_id: uuid.UUID,
        node: RenewalNode,
        business_date: date,
        run_id: uuid.UUID | None,
        actor: str,
        dry_run: bool,
    ) -> _Outcome:
        with self._factory() as session:
            tx = session.begin()
            try:
                lease = session.get(
                    Lease, lease_id, with_for_update=not dry_run, populate_existing=True
                )
                if lease is None:
                    tx.rollback()
                    return _Outcome("ineligible", "lease_missing")
                tenant = session.get(Tenant, lease.tenant_id)
                site = session.execute(
                    select(SiteSettings).where(
                        SiteSettings.org_id == lease.org_id,
                        SiteSettings.site_id == lease.site_id,
                    )
                ).scalars().first()
                eligibility = evaluate_lease(lease, tenant, business_date=business_date)
                if not eligibility.eligible:
                    tx.rollback()
                    return _Outcome("ineligible", eligibility.reasons[0])
                assignment = resolve_assignment(tenant, site)
                now = self._clock.now()
                task = RenewalTask(
                    org_id=lease.org_id,
                    site_id=lease.site_id,
                    lease_id=lease.id,
                    tenant_id=tenant.id,
                    node_code=node.code,
                    due_on=task_due_on(lease.ends_on, node),
                    business_date=business_date,
                    status="pending",
                    assignee_member_manager_id=assignment.member_manager_id,
                    assignee_leasing_consultant_id=assignment.leasing_consultant_id,
                    cc_ops_supervisor_id=assignment.ops_supervisor_id,
                    assignment_incomplete=assignment.incomplete,
                    run_id=run_id,
                    created_by=actor,
                    created_at=now,
                    updated_at=now,
                    snapshot={
                        "tenant_name": tenant.name,
                        "contract_no": lease.contract_no,
                        "ends_on": lease.ends_on.isoformat(),
                        "monthly_rent_cents": int(lease.monthly_rent_cents),
                        "currency": lease.currency,
                        "node_code": node.code,
                        "node_days": node.days,
                        "assignment": assignment.as_dict(),
                    },
                )
                try:
                    with session.begin_nested():
                        session.add(task)
                        session.flush()
                        enqueue_todo_event(
                            session,
                            task=task,
                            tenant=tenant,
                            lease=lease,
                            assignment=assignment,
                            node=node,
                            settings=self._settings,
                            created_by=actor,
                            now=now,
                        )
                        session.flush()
                except IntegrityError:
                    tx.rollback()
                    logger.info(
                        "renewal.task.duplicate",
                        extra={
                            "lease_id": str(lease_id),
                            "node_code": node.code,
                            "business_date": business_date.isoformat(),
                        },
                    )
                    return _Outcome("duplicate")
                if dry_run:
                    tx.rollback()
                else:
                    tx.commit()
                return _Outcome(
                    "created",
                    assignment_incomplete=assignment.incomplete,
                )
            except Exception:
                tx.rollback()
                raise
            finally:
                session.close()

    # ---- 运行记录 ---------------------------------------------------
    def _start_run(
        self, run_id: uuid.UUID, business_date: date, trigger: str, started_at, actor: str
    ) -> None:
        with self._factory() as session, session.begin():
            session.add(
                RenewalRun(
                    id=run_id,
                    business_date=business_date,
                    trigger=trigger,
                    status="running",
                    started_at=started_at,
                    created_by=actor,
                    created_at=started_at,
                    updated_at=started_at,
                )
            )

    def _finish_run(self, run_id: uuid.UUID, *, status: str, summary: RunSummary) -> None:
        with self._factory() as session, session.begin():
            run = session.get(RenewalRun, run_id)
            if run is None:
                return
            run.status = status
            run.finished_at = self._clock.now()
            run.leases_scanned = summary.leases_scanned
            run.tasks_created = summary.tasks_created
            run.duplicates = summary.duplicates
            run.ineligible = summary.ineligible
            run.outbox_written = summary.outbox_written
            run.assignment_incomplete = summary.assignment_incomplete
            run.skip_reasons = dict(summary.skip_reasons)
            run.duration_ms = summary.duration_ms
            run.error = summary.error


def summary_line(summary: RunSummary) -> str:
    """一行可检索的运行摘要，便于 cron 日志与告警规则匹配。"""
    return (
        f"renewal_run status={summary.status} business_date={summary.business_date.isoformat()} "
        f"scanned={summary.leases_scanned} created={summary.tasks_created} "
        f"duplicates={summary.duplicates} ineligible={summary.ineligible} "
        f"outbox={summary.outbox_written} duration_ms={summary.duration_ms}"
    )
