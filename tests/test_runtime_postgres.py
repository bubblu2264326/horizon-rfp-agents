"""The same runtime against real Postgres (embedded via `pgserver`, so no system install is needed).

Covers what SQLite cannot: `FOR UPDATE SKIP LOCKED` claiming under contention, per-tenant advisory locks
for admission control, JSONB columns, and the LangGraph Postgres checkpointer resuming a killed run.
Skipped cleanly when pgserver is not installed or Postgres cannot start on this machine.
"""

from __future__ import annotations

import threading
import uuid

import pytest

from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.runtime import db
from horizon_rfp_agents.runtime.store import EventConflict, LimitExceeded
from runtime_support import runtime
from test_runtime_runs import kill_and_resume

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def pg_uri(tmp_path_factory):
    pgserver = pytest.importorskip("pgserver")
    psycopg = pytest.importorskip("psycopg")
    try:
        srv = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
        uri = srv.get_uri()
        with psycopg.connect(uri) as c:
            c.execute("select 1")
    except Exception as e:  # pragma: no cover - environment dependent
        pytest.skip(f"embedded Postgres unavailable: {e}")
    yield uri
    srv.cleanup()


@pytest.fixture
def pg_db(pg_uri):
    """A fresh database per test."""
    import psycopg

    name = f"t_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(pg_uri, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    return pg_uri.replace("/postgres?", f"/{name}?")


def rec(rid, tenant="default", status="queued", mode="live"):
    return {"id": rid, "tenant_id": tenant, "kind": "base", "mode": mode, "status": status, "summary": {}}


def test_migrations_store_and_fencing_on_postgres(pg_db, tmp_path):
    rt = runtime(tmp_path, db=pg_db)
    assert rt.engine.dialect.name == "postgresql"
    assert db.schema_status(rt.engine) == ("0001_initial", "0001_initial")
    assert rt.readiness()["ok"]
    inputs = {"rfp": {"zeta": 1, "alpha": {"long_key": [1, 2], "b": None}}}
    rt.store.create_run(rec("r1"), inputs)
    got = rt.store.get_inputs("r1")
    assert got == inputs
    assert list(got["rfp"]) == ["zeta", "alpha"] and list(got["rfp"]["alpha"]) == ["long_key", "b"]  # order kept
    ev = {"seq": 0, "ts": 1.0, "type": "log", "node": "qa", "msg": "m", "data": {"gates": [{"gate": "G1"}]}}
    rt.store.append_event("r1", ev)
    with pytest.raises(EventConflict):
        rt.store.append_event("r1", ev)
    assert rt.store.events("r1")[0]["data"]["gates"][0]["gate"] == "G1"
    rt.close()


def test_skip_locked_claims_each_job_exactly_once(pg_db, tmp_path):
    rt = runtime(tmp_path, db=pg_db)
    n = 30
    for i in range(n):
        rt.store.create_run(rec(f"r{i:02d}"), {})
        rt.queue.enqueue(f"r{i:02d}", "default")
    got: list[str] = []
    lock = threading.Lock()

    def claimer(wid: str) -> None:
        while (j := rt.queue.claim(wid)) is not None:
            with lock:
                got.append(j.run_id)

    ts = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=120)
    assert sorted(got) == [f"r{i:02d}" for i in range(n)]
    assert rt.queue.depth() == {"queued": 0, "running": n}
    rt.close()


def test_admission_is_atomic_across_concurrent_submissions(pg_db, tmp_path):
    rt = runtime(tmp_path, db=pg_db, tenant_max_concurrent=3)
    ok, refused = [], []

    def submit() -> None:
        try:
            ok.append(rt.submit(load_rfp(), mode="replay")["id"])
        except LimitExceeded:
            refused.append(1)

    ts = [threading.Thread(target=submit) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=120)
    assert len(ok) == 3 and len(refused) == 5 and len(set(ok)) == 3
    rt.close()


@pytest.mark.slow
def test_killed_worker_resumes_from_postgres_checkpoint(pg_db, tmp_path):
    kill_and_resume(tmp_path, pg_db)
