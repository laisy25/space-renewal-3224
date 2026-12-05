"""S3-SOP 待办接口桩：只实现本工单需要的写入与查询，用于本地联调。

真实对接点见 docs/integration-points.md；此桩不落库，进程内保存，重启清空。
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

STUB_TOKEN = os.environ.get("SOP_STUB_TOKEN", "").strip()

app = FastAPI(title="SOP 待办接口桩（S3-SOP mock）", version="0.1.0")
_store: dict[str, dict] = {}
_idempotency: dict[str, str] = {}
_lock = threading.Lock()


class Assignee(BaseModel):
    role: str
    staff_id: str


class TodoIn(BaseModel):
    schema_version: str = "1.0"
    source_system: str
    event_type: str
    todo_id: str
    source_key: str
    idempotency_key: str
    title: str = Field(min_length=1)
    description: str = ""
    priority: str = "normal"
    status: str = "pending"
    due_on: str
    org_id: str
    site_id: str
    assignees: list[Assignee] = []
    cc: list[Assignee] = []
    links: dict[str, str] = {}
    metadata: dict = {}
    created_at: str | None = None


def _check_token(token: str | None) -> None:
    if STUB_TOKEN and token != STUB_TOKEN:
        raise HTTPException(status_code=401, detail="invalid stub token")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "stored": len(_store)}


@app.post("/internal/todos", status_code=201)
async def create_todo(
    payload: TodoIn,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    authorization: str | None = Header(default=None),
):
    token = authorization.split(" ", 1)[1] if authorization and " " in authorization else None
    _check_token(token)
    key = (idempotency_key or payload.idempotency_key or payload.todo_id).strip()
    with _lock:
        existing = _idempotency.get(key)
        if existing:
            return {"status": "duplicate", "todo_id": existing, "idempotency_key": key}
        if payload.todo_id in _store:
            _idempotency[key] = payload.todo_id
            return {"status": "duplicate", "todo_id": payload.todo_id, "idempotency_key": key}
        _store[payload.todo_id] = {
            "todo_id": payload.todo_id,
            "idempotency_key": key,
            "org_id": payload.org_id,
            "site_id": payload.site_id,
            "title": payload.title,
            "description": payload.description,
            "priority": payload.priority,
            "status": payload.status,
            "due_on": payload.due_on,
            "assignees": [a.model_dump() for a in payload.assignees],
            "cc": [a.model_dump() for a in payload.cc],
            "metadata": payload.metadata,
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
        _idempotency[key] = payload.todo_id
    return {"status": "created", "todo_id": payload.todo_id, "idempotency_key": key}


@app.get("/internal/todos")
def list_todos() -> dict:
    with _lock:
        return {"total": len(_store), "items": list(_store.values())}


@app.get("/internal/todos/{todo_id}")
def get_todo(todo_id: str) -> dict:
    with _lock:
        item = _store.get(todo_id)
    if item is None:
        raise HTTPException(status_code=404, detail="todo not found")
    return item


@app.delete("/internal/_state")
def reset_state() -> dict:
    with _lock:
        _store.clear()
        _idempotency.clear()
    return {"status": "reset"}


def run() -> None:  # pragma: no cover - 手工联调入口
    import uvicorn

    port = int(os.environ.get("SOP_STUB_PORT", "8080"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":  # pragma: no cover
    run()
