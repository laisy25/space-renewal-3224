"""联调演示：真实 HTTP 调用 SOP 接口桩，验证「待办 → outbox → 投递 → 幂等」。

用法：
    pip install -r requirements.txt
    DATABASE_URL=postgresql+psycopg://... INTERNAL_API_TOKEN=demo-token-0123456789abcdef \
        python scripts/demo_outbox_http.py

脚本只操作演示库（会清空本工单 6 张表），不会碰真实数据。
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import uvicorn

os.environ.setdefault("INTERNAL_API_TOKEN", "demo-token-0123456789abcdef")

from sqlalchemy import func, select, text

from app.core.clock import FrozenClock, local_date
from app.core.config import load_settings
from app.db.base import Base
from app.db.models import Lease, OutboxEvent, RenewalTask, SiteSettings, Tenant
from app.db.session import build_session_factory, create_engine_from_settings
from app.domain.generator import RenewalTaskGenerator
from app.domain.outbox import OutboxDispatcher
from app.stubs.sop_engine import app as stub_app

TABLES = "renewal_tasks, outbox_events, renewal_runs, leases, site_settings, tenants"


def wait_for_stub(base_url: str, timeout_seconds: float = 10.0) -> None:
    deadline = time.time() + timeout_seconds
    with httpx.Client(base_url=base_url, timeout=1.0, trust_env=False) as client:
        while time.time() < deadline:
            try:
                if client.get("/healthz").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    raise RuntimeError("SOP 接口桩未在超时时间内就绪")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args()

    settings = load_settings()
    engine = create_engine_from_settings(settings)
    factory = build_session_factory(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))

    org_id, site_id = uuid.uuid4(), uuid.uuid4()
    manager_id, consultant_id, supervisor_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    clock = FrozenClock(datetime.combine(date.today(), datetime.min.time(), tzinfo=timezone.utc))
    business_day = local_date(clock.now(), settings.timezone)
    with factory() as session, session.begin():
        session.add(
            SiteSettings(
                org_id=org_id,
                site_id=site_id,
                ops_supervisor_id=supervisor_id,
                default_leasing_consultant_id=consultant_id,
            )
        )
        tenant = Tenant(
            org_id=org_id,
            site_id=site_id,
            name="云栖智造（虚构）",
            status="active",
            member_manager_id=manager_id,
            leasing_consultant_id=None,
        )
        session.add(tenant)
        session.flush()
        session.add(
            Lease(
                org_id=org_id,
                site_id=site_id,
                tenant_id=tenant.id,
                contract_no="L-2026-DEMO",
                starts_on=business_day - timedelta(days=365),
                ends_on=business_day + timedelta(days=60),
                status="active",
                monthly_rent_cents=886600,
                deposit_cents=1773200,
            )
        )

    server = uvicorn.Server(
        uvicorn.Config(stub_app, host="127.0.0.1", port=args.port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{args.port}"
    wait_for_stub(base_url)

    demo_settings = dataclasses.replace(
        settings,
        sop_base_url=base_url,
        sop_api_token="demo-sop-token",
        sop_timeout_seconds=5.0,
    )
    generator = RenewalTaskGenerator(
        session_factory=factory, settings=demo_settings, clock=clock, engine=engine
    )
    summary = generator.run(business_day, trigger="manual")
    dispatcher = OutboxDispatcher(factory, demo_settings, clock)
    first = dispatcher.dispatch_batch()
    second = dispatcher.dispatch_batch()

    with httpx.Client(base_url=base_url, timeout=5.0, trust_env=False) as client:
        todos = client.get("/internal/todos").json()
        replay = client.post(
            "/internal/todos",
            headers={"Idempotency-Key": f"renewal:{todos['items'][0]['metadata']['lease_id']}:D60"},
            json={
                "schema_version": "1.0",
                "source_system": "space-platform",
                "event_type": "sop.todo.create",
                "todo_id": "replay-check",
                "source_key": "replay",
                "idempotency_key": "replay",
                "title": "重复投递检查",
                "due_on": business_day.isoformat(),
                "org_id": str(org_id),
                "site_id": str(site_id),
                "metadata": {},
            },
        ).json()

    with factory() as session:
        task_rows = session.execute(select(func.count()).select_from(RenewalTask)).scalar()
        event_rows = session.execute(
            select(OutboxEvent.status, func.count()).group_by(OutboxEvent.status)
        ).all()

    report = {
        "business_date": business_day.isoformat(),
        "generator": summary.as_dict(),
        "dispatch_first": first.as_dict(),
        "dispatch_second": second.as_dict(),
        "sop_todos_received": todos["total"],
        "sop_todo": todos["items"][0] if todos["items"] else None,
        "replay_response": replay,
        "db_tasks": task_rows,
        "db_outbox": {status: count for status, count in event_rows},
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    server.should_exit = True
    thread.join(timeout=5)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
