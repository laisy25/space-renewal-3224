"""内部 HTTP 接口：鉴权、手动触发、查询、指标、试跑。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from tests.support import list_events, list_tasks, latest_run


def test_healthz(api_client):
    response = api_client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "space-renewal"
    assert body["version"] == "1.0.0"


def test_readyz_reports_database(api_client):
    response = api_client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_manual_run_requires_token(bare_client):
    response = bare_client.post("/internal/renewal/runs", json={})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_manual_run_rejects_wrong_token(bare_client):
    response = bare_client.post(
        "/internal/renewal/runs", json={}, headers={"X-Internal-Token": "wrong-token"}
    )
    assert response.status_code == 401


def test_manual_run_creates_tasks(api_client, seed):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    response = api_client.post(
        "/internal/renewal/runs",
        json={"business_date": "2026-03-02", "trigger": "manual"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["tasks_created"] == 1
    assert body["business_date"] == "2026-03-02"
    assert body["run_id"]
    assert len(list_tasks(api_client.app.state.ctx.session_factory)) == 1


def test_manual_run_rejects_business_date_out_of_window(api_client, seed):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 2, 1))

    response = api_client.post(
        "/internal/renewal/runs", json={"business_date": "2026-01-01", "trigger": "manual"}
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]["business_date"] == "2026-01-01"


def test_manual_run_dry_run_does_not_persist(api_client, seed, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    response = api_client.post(
        "/internal/renewal/runs",
        json={"business_date": "2026-03-02", "trigger": "manual", "dry_run": True},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "dry_run"
    assert response.json()["tasks_created"] == 1
    assert list_tasks(factory) == []
    assert list_events(factory) == []
    assert latest_run(factory) is None


def test_list_tasks_filters_by_node(api_client, seed, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    seed.lease(tenant, ends_on=date(2026, 4, 1), contract_no="L-30")
    api_client.post("/internal/renewal/runs", json={"business_date": "2026-03-02"})

    d60 = api_client.get("/internal/renewal/tasks", params={"node_code": "D60"}).json()
    d30 = api_client.get("/internal/renewal/tasks", params={"node_code": "D30"}).json()
    invalid = api_client.get("/internal/renewal/tasks", params={"node_code": "D90"})

    assert d60["total"] == 1
    assert d30["total"] == 1
    assert d60["items"][0]["node_code"] == "D60"
    assert invalid.status_code == 422


def test_list_tasks_filters_by_lease(api_client, seed):
    tenant = seed.tenant()
    lease = seed.lease(tenant, ends_on=date(2026, 5, 1))
    api_client.post("/internal/renewal/runs", json={"business_date": "2026-03-02"})

    body = api_client.get(
        "/internal/renewal/tasks", params={"lease_id": str(lease.id)}
    ).json()
    empty = api_client.get(
        "/internal/renewal/tasks", params={"lease_id": str(uuid.uuid4())}
    ).json()

    assert body["total"] == 1
    assert body["items"][0]["lease_id"] == str(lease.id)
    assert empty["total"] == 0


def test_get_run_by_id_and_404(api_client, seed):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    run_id = api_client.post(
        "/internal/renewal/runs", json={"business_date": "2026-03-02"}
    ).json()["run_id"]

    found = api_client.get(f"/internal/renewal/runs/{run_id}")
    missing = api_client.get(f"/internal/renewal/runs/{uuid.uuid4()}")

    assert found.status_code == 200
    assert found.json()["status"] == "succeeded"
    assert found.json()["tasks_created"] == 1
    assert missing.status_code == 404


def test_list_runs(api_client, seed):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    api_client.post("/internal/renewal/runs", json={"business_date": "2026-03-02"})

    body = api_client.get("/internal/renewal/runs").json()

    assert len(body["items"]) == 1
    assert body["items"][0]["trigger"] == "manual"


def test_dispatch_endpoint_without_events(api_client):
    response = api_client.post("/internal/renewal/dispatch-outbox", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["sent"] == 0
    assert body["dead"] == 0


def test_metrics_endpoint_exposes_counters(api_client, seed):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    api_client.post("/internal/renewal/runs", json={"business_date": "2026-03-02"})

    response = api_client.get("/metrics")

    assert response.status_code == 200
    text = response.text
    assert 'renewal_runs_total{status="succeeded"} 1' in text
    assert "renewal_tasks_created_total 1" in text
