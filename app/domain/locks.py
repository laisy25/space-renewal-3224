"""运行锁：同一时刻只允许一个生成任务在跑。

生产用 PostgreSQL 会话级 advisory lock（不依赖 Redis 额外组件，也不会因过期时间漂移误放行）；
SQLite/单机场景退化为进程内空锁。
"""
from __future__ import annotations

import uuid
from typing import Protocol

from sqlalchemy import Engine, text


class RunLock(Protocol):
    def acquire(self) -> bool: ...

    def release(self) -> None: ...


class NullLock:
    """单机/测试场景：不做互斥。"""

    def __init__(self) -> None:
        self._held = False
        self._token = uuid.uuid4()

    def acquire(self) -> bool:
        self._held = True
        return True

    def release(self) -> None:
        self._held = False


class PostgresAdvisoryLock:
    """pg_try_advisory_lock：拿不到立即返回 False，不排队、不阻塞调度线程。"""

    def __init__(self, engine: Engine, key: int) -> None:
        self._engine = engine
        self._key = int(key)
        self._conn = None

    def acquire(self) -> bool:
        conn = self._engine.connect()
        try:
            acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": self._key}).scalar())
        except Exception:
            conn.close()
            raise
        if not acquired:
            conn.close()
            return False
        self._conn = conn
        return True

    def release(self) -> None:
        if self._conn is None:
            return
        try:
            self._conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self._key})
            self._conn.commit()
        finally:
            self._conn.close()
            self._conn = None


def build_lock(engine: Engine, key: int) -> RunLock:
    if engine.dialect.name == "postgresql":
        return PostgresAdvisoryLock(engine, key)
    return NullLock()
