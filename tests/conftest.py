"""测试基座：真实 PostgreSQL 16 + Alembic 迁移 + 冻结时钟。

运行前设置 TEST_DATABASE_URL（或 DATABASE_URL），例如：
    TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/renewal_test
"""
from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
TEST_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not TEST_URL:
    raise RuntimeError(
        "测试需要 PostgreSQL 16：请设置 TEST_DATABASE_URL="
        "postgresql+psycopg://user@127.0.0.1:5432/renewal_test"
    )
os.environ["DATABASE_URL"] = TEST_URL
os.environ["TEST_DATABASE_URL"] = TEST_URL

from app.core.clock import FrozenClock  # noqa: E402
from app.db.session import build_session_factory  # noqa: E402
from app.domain.generator import RenewalTaskGenerator  # noqa: E402
from app.domain.outbox import OutboxDispatcher  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.support import TOKEN, Seeder, SopStub, make_settings  # noqa: E402

TABLES = "renewal_tasks, outbox_events, renewal_runs, leases, site_settings, tenants"
BUSINESS_MOMENT = datetime(2026, 3, 2, 2, 10, tzinfo=ZoneInfo("Asia/Shanghai"))


@pytest.fixture(scope="session")
def engine():
    env = dict(os.environ)
    env["DATABASE_URL"] = TEST_URL
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if migration.returncode != 0:
        raise RuntimeError(f"alembic upgrade head 失败：{migration.stderr}")
    created = create_engine(TEST_URL, pool_pre_ping=True, future=True)
    yield created
    created.dispose()


@pytest.fixture(autouse=True)
def clean_database(engine):
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield


@pytest.fixture
def factory(engine):
    return build_session_factory(engine)


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def clock():
    return FrozenClock(BUSINESS_MOMENT)


@pytest.fixture
def seed(factory):
    return Seeder(factory)


@pytest.fixture
def make_generator(factory, settings, engine, clock):
    def build(**overrides):
        effective = dataclasses.replace(settings, **overrides) if overrides else settings
        return RenewalTaskGenerator(
            session_factory=factory, settings=effective, clock=clock, engine=engine
        )

    return build


@pytest.fixture
def generator(make_generator):
    return make_generator()


@pytest.fixture
def stub():
    return SopStub()


@pytest.fixture
def make_dispatcher(factory, settings, clock):
    def build(*, effective_settings=None, client=None):
        dispatcher_settings = effective_settings or settings
        return OutboxDispatcher(
            factory, dispatcher_settings, clock, client=client
        )

    return build


@pytest.fixture
def dispatcher(make_dispatcher, stub):
    client = stub.client()
    try:
        yield make_dispatcher(client=client)
    finally:
        client.close()


@pytest.fixture
def api_client(settings, factory, engine, clock):
    application = create_app(
        settings, engine=engine, session_factory=factory, clock=clock
    )
    with TestClient(application) as client:
        client.headers.update({"X-Internal-Token": TOKEN})
        yield client


@pytest.fixture
def bare_client(settings, factory, engine, clock):
    application = create_app(
        settings, engine=engine, session_factory=factory, clock=clock
    )
    with TestClient(application) as client:
        yield client
