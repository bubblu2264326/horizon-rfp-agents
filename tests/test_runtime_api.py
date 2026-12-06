"""HTTP surface of the runtime: operational endpoints, API keys and tenants, admission control,
cancellation and revision submission. Runs are enqueued but not executed here (no worker)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from horizon_rfp_agents import api as api_module
from horizon_rfp_agents.runtime import set_runtime
from horizon_rfp_agents.runtime.auth import hash_key
from runtime_support import runtime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def rt(tmp_path):
    r = runtime(tmp_path)  # SQLite + DB queue; nothing consumes the queue in these tests
    prev = set_runtime(r)
    yield r
    set_runtime(prev)
    r.close()


@pytest.fixture
def client(rt):
    return TestClient(api_module.app)


@pytest.fixture
def keyed(monkeypatch, client):
    monkeypatch.setattr(api_module, "API_KEYS", {hash_key("key-acme"): "acme", hash_key("key-globex"): "globex"})
    return client


def test_liveness_readiness_metrics(client, rt, monkeypatch):
    assert client.get("/healthz").json() == {"ok": True}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["checks"] == {
        "store": "ok",
        "queue": "ok",
        "object_store": "ok",
        "events": "ok",
    }

    def down():
        raise ConnectionError("db unreachable")

    monkeypatch.setattr(rt.store, "ping", down)
    bad = client.get("/readyz")
    assert bad.status_code == 503 and "db unreachable" in bad.json()["checks"]["store"]
    m = client.get("/metrics")
    assert m.status_code == 200 and m.headers["content-type"].startswith("text/plain")
    assert 'horizon_queue_depth{state="queued"}' in m.text
    assert client.get("/api/health").json()["backends"]["queue"] == "db"


def test_run_contract_is_backward_compatible(client):
    run = client.post("/api/runs", json={"mode": "replay"}).json()
    for k in ("id", "kind", "mode", "status", "baseline", "created", "finished", "error", "summary"):
        assert k in run
    assert run["kind"] == "base" and run["status"] == "queued" and run["summary"] == {}
    assert client.get(f"/api/runs/{run['id']}").json()["id"] == run["id"]
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get(f"/api/runs/{run['id']}/files/deck.pptx").status_code == 404  # not produced yet
    assert client.get(f"/api/runs/{run['id']}/files/.env").status_code == 404


def test_api_keys_and_tenant_isolation(keyed):
    assert keyed.get("/api/runs").status_code == 401
    assert keyed.get("/api/runs", headers={"X-API-Key": "wrong"}).status_code == 401
    assert keyed.get("/healthz").status_code == 200 and keyed.get("/metrics").status_code == 200
    acme = {"X-API-Key": "key-acme"}
    globex = {"X-API-Key": "key-globex"}
    run = keyed.post("/api/runs", json={"mode": "replay"}, headers=acme).json()
    assert run["tenant_id"] == "acme"
    assert [r["id"] for r in keyed.get("/api/runs", headers=acme).json()] == [run["id"]]
    assert keyed.get("/api/runs", headers=globex).json() == []
    for path in (f"/api/runs/{run['id']}", f"/api/runs/{run['id']}/events", f"/api/runs/{run['id']}/files/slides.json"):
        assert keyed.get(path, headers=globex).status_code == 404
    assert keyed.post(f"/api/runs/{run['id']}/cancel", headers=globex).status_code == 404


def test_concurrency_and_budget_limits_return_429(client, rt, monkeypatch):
    monkeypatch.setattr(rt, "settings", rt.settings.__class__(**{**rt.settings.__dict__, "tenant_max_concurrent": 1}))
    assert client.post("/api/runs", json={"mode": "replay"}).status_code == 202
    r = client.post("/api/runs", json={"mode": "replay"})
    assert r.status_code == 429 and r.json()["detail"]["reason"] == "concurrency"
    monkeypatch.setattr(
        rt,
        "settings",
        rt.settings.__class__(**{**rt.settings.__dict__, "tenant_max_concurrent": 10, "tenant_daily_budget_usd": 0.5}),
    )
    r = client.post("/api/runs", json={"mode": "live"})  # a live run reserves the per-run budget cap ($1.50)
    assert r.status_code == 429 and r.json()["detail"]["reason"] == "budget"
    assert client.post("/api/runs", json={"mode": "replay"}).status_code == 202  # replays are free


def test_cancel_queued_run_ends_its_stream(client):
    run = client.post("/api/runs", json={"mode": "replay"}).json()
    out = client.post(f"/api/runs/{run['id']}/cancel")
    assert out.status_code == 202 and out.json()["status"] == "cancelled"
    with client.stream("GET", f"/api/runs/{run['id']}/events") as s:
        body = "".join(s.iter_text())
    assert "event: run_end" in body and '"cancelled"' in body and body.rstrip().endswith("data: {}")
    assert client.post(f"/api/runs/{run['id']}/cancel").json()["status"] == "cancelled"  # idempotent


def test_revision_is_stored_with_its_inputs(client, rt):
    diff = yaml.safe_load((ROOT / "data/rfp/revisions/budget_6m.yaml").read_text())
    r = client.post("/api/revisions", json={"diff": diff, "mode": "replay"})
    assert r.status_code == 202
    run = r.json()
    assert run["kind"] == "revised" and run["baseline"] is None
    assert rt.store.get_inputs(run["id"])["rfp"]["version"].endswith("+rev")
    assert rt.artifact_exists(run["id"], "requirement_diff.json") and rt.artifact_exists(run["id"], "rfp_input.yaml")
    assert client.post("/api/revisions", json={"diff": diff, "baseline": "not-a-run"}).status_code == 404
