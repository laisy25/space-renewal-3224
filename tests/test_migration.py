"""迁移与模型一致性：从零 upgrade 到 head，表结构与 ORM 声明一致。"""
from __future__ import annotations

from sqlalchemy import inspect, text

from app.db.base import Base

EXPECTED_TABLES = {
    "tenants",
    "site_settings",
    "leases",
    "renewal_tasks",
    "outbox_events",
    "renewal_runs",
}


def test_alembic_version_is_head(engine):
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "0001_renewal_schema"


def test_all_tables_exist(engine):
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables


def test_columns_match_models(engine):
    inspector = inspect(engine)
    for table in Base.metadata.sorted_tables:
        database_columns = {column["name"] for column in inspector.get_columns(table.name)}
        model_columns = {column.name for column in table.columns}
        assert database_columns == model_columns, table.name


def test_renewal_task_unique_constraint(engine):
    constraints = inspect(engine).get_unique_constraints("renewal_tasks")
    columns = {tuple(sorted(item["column_names"])) for item in constraints}
    assert ("lease_id", "node_code") in columns


def test_lease_check_constraints(engine):
    constraints = inspect(engine).get_check_constraints("leases")
    names = {item["name"] for item in constraints}
    assert {"ck_leases_status", "ck_leases_renewal_decision", "ck_leases_date_order"} <= names
