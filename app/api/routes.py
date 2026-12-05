"""内部接口：健康检查、手动触发、待办查询、outbox 投递。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from app import SERVICE_NAME, __version__
from app.api.deps import AppContext, get_context, require_internal_token
from app.core.clock import local_date
from app.core.errors import ValidationError
from app.db.models import RenewalRun, RenewalTask
from app.domain.generator import RenewalTaskGenerator
from app.domain.outbox import OutboxDispatcher

router = APIRouter()


class RunRequest(BaseModel):
    business_date: date | None = None
    trigger: Literal["manual", "scheduled", "catch_up"] = "manual"
    dry_run: bool = False


class DispatchRequest(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=1000)


class TaskOut(BaseModel):
    id: uuid.UUID
    lease_id: uuid.UUID
    tenant_id: uuid.UUID
    node_code: str
    due_on: date
    business_date: date
    status: str
    assignee_member_manager_id: uuid.UUID | None
    assignee_leasing_consultant_id: uuid.UUID | None
    cc_ops_supervisor_id: uuid.UUID | None
    assignment_incomplete: bool
    created_at: datetime


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "service": SERVICE_NAME, "version": __version__}


@router.get("/readyz")
def readyz(response: Response, ctx: AppContext = Depends(get_context)) -> dict:
    try:
        with ctx.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # 依赖不可用 → 503，让编排系统摘流量
        response.status_code = 503
        return {"status": "unavailable", "database": "down", "error": type(exc).__name__}
    return {"status": "ok", "database": "ok"}


@router.get("/metrics", include_in_schema=False)
def metrics(ctx: AppContext = Depends(get_context)):
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(ctx.metrics.render(), media_type="text/plain; version=0.0.4")


@router.post("/internal/renewal/runs", dependencies=[Depends(require_internal_token)])
def trigger_run(
    payload: RunRequest, ctx: AppContext = Depends(get_context)
) -> dict:
    today = local_date(ctx.clock.now(), ctx.settings.timezone)
    business_day = payload.business_date or today
    earliest = today - timedelta(days=ctx.settings.backfill_window_days)
    latest = today + timedelta(days=1)
    if business_day < earliest or business_day > latest:
        raise ValidationError(
            f"business_date 超出允许范围 {earliest.isoformat()} ~ {latest.isoformat()}",
            details={"business_date": business_day.isoformat()},
        )
    generator = RenewalTaskGenerator(
        session_factory=ctx.session_factory,
        settings=ctx.settings,
        clock=ctx.clock,
        engine=ctx.engine,
    )
    summary = generator.run(
        business_day, trigger=payload.trigger, dry_run=payload.dry_run
    )
    labels = {"status": summary.status}
    ctx.metrics.inc("renewal_runs_total", labels)
    ctx.metrics.inc("renewal_tasks_created_total", value=summary.tasks_created)
    ctx.metrics.inc("renewal_duplicates_total", value=summary.duplicates)
    return summary.as_dict()


@router.post("/internal/renewal/dispatch-outbox", dependencies=[Depends(require_internal_token)])
def dispatch_outbox(
    payload: DispatchRequest | None = None, ctx: AppContext = Depends(get_context)
) -> dict:
    dispatcher = OutboxDispatcher(ctx.session_factory, ctx.settings, ctx.clock)
    result = dispatcher.dispatch_batch(limit=(payload.limit if payload else None))
    ctx.metrics.inc("outbox_sent_total", value=result.sent)
    ctx.metrics.inc("outbox_dead_total", value=result.dead)
    ctx.metrics.inc("outbox_retried_total", value=result.retried)
    return result.as_dict()


@router.get("/internal/renewal/tasks", dependencies=[Depends(require_internal_token)])
def list_tasks(
    ctx: AppContext = Depends(get_context),
    lease_id: uuid.UUID | None = None,
    node_code: str | None = Query(default=None, pattern="^(D60|D30)$"),
    status: str | None = Query(default=None, pattern="^(pending|acknowledged|done|cancelled)$"),
    assignee_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    stmt = select(RenewalTask).where(RenewalTask.deleted_at.is_(None))
    if lease_id is not None:
        stmt = stmt.where(RenewalTask.lease_id == lease_id)
    if node_code is not None:
        stmt = stmt.where(RenewalTask.node_code == node_code)
    if status is not None:
        stmt = stmt.where(RenewalTask.status == status)
    if assignee_id is not None:
        stmt = stmt.where(RenewalTask.assignee_member_manager_id == assignee_id)
    with ctx.session_factory() as session:
        total = session.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
        rows = (
            session.execute(
                stmt.order_by(RenewalTask.due_on, RenewalTask.created_at).limit(limit).offset(offset)
            ).scalars().all()
        )
        items = [TaskOut.model_validate(row, from_attributes=True).model_dump() for row in rows]
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/internal/renewal/runs", dependencies=[Depends(require_internal_token)])
def list_runs(
    ctx: AppContext = Depends(get_context),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    with ctx.session_factory() as session:
        rows = (
            session.execute(
                select(RenewalRun).order_by(RenewalRun.started_at.desc()).limit(limit)
            ).scalars().all()
        )
        return {"items": [_run_out(row) for row in rows]}


@router.get("/internal/renewal/runs/{run_id}", dependencies=[Depends(require_internal_token)])
def get_run(run_id: uuid.UUID, ctx: AppContext = Depends(get_context)) -> dict:
    with ctx.session_factory() as session:
        row = session.get(RenewalRun, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="run not found")
        return _run_out(row)


def _run_out(row: RenewalRun) -> dict:
    return {
        "id": str(row.id),
        "business_date": row.business_date.isoformat(),
        "trigger": row.trigger,
        "status": row.status,
        "started_at": row.started_at.isoformat(),
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "leases_scanned": row.leases_scanned,
        "tasks_created": row.tasks_created,
        "duplicates": row.duplicates,
        "ineligible": row.ineligible,
        "outbox_written": row.outbox_written,
        "assignment_incomplete": row.assignment_incomplete,
        "skip_reasons": row.skip_reasons,
        "duration_ms": row.duration_ms,
        "error": row.error,
    }
