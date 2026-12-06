"""End-to-end runtime behaviour with real pipeline runs, offline: every model call is served from the
committed record/replay cache (mode "replay"), so these cost $0 and need no API keys."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from horizon_rfp_agents import api as api_module
from horizon_rfp_agents.graph import Pipeline
from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.runtime import build_runtime, db, set_runtime
from runtime_support import RUN_TIMEOUT_S, WorkerThread, node_starts, runtime, settings, terminal, wait_for

pytestmark = pytest.mark.slow


@pytest.fixture
def use_runtime():
    """Point the API module at a given runtime for the duration of a test."""
    prev: list = []

    def _use(rt):
        prev.append(set_runtime(rt))
        return TestClient(api_module.app)

    yield _use
    if prev:
        set_runtime(prev[0])


def after_resume(rt, run_id: str) -> list[str]:
    evs = rt.store.events(run_id)
    i = max(i for i, e in enumerate(evs) if e["type"] == "run_resumed")
    return [e["node"] for e in evs[i:] if e["type"] == "node_start"]


def test_inline_api_run_streams_and_serves_artefacts(tmp_path, use_runtime):
    """Dev mode (no external services): POST -> run in the API process -> SSE timeline -> files -> metrics."""
    rt = runtime(tmp_path, db=None)
    client = use_runtime(rt)
    r = client.post("/api/runs", json={"mode": "replay"})
    assert r.status_code == 202
    run = r.json()
    assert run["status"] in ("queued", "running") and run["tenant_id"] == "default"  # inline: may start at once
    with client.stream("GET", f"/api/runs/{run['id']}/events") as s:  # follows live until run_end
        body = "".join(s.iter_text())
    assert "event: run_start" in body and "event: node_end" in body and "event: llm_call" in body
    assert body.rstrip().endswith("event: eof\ndata: {}")
    done = wait_for(lambda: terminal(rt, run["id"]), 30)
    assert done["status"] == "succeeded" and done["summary"]["headline"]
    assert client.get("/api/runs").json()[0]["id"] == run["id"]
    deck = client.get(f"/api/runs/{run['id']}/files/deck.pptx")
    assert deck.status_code == 200 and deck.content[:2] == b"PK"
    assert (tmp_path / "runs" / run["id"] / "status.json").exists()  # the original on-disk layout
    assert (tmp_path / "runs" / "LATEST").read_text() == run["id"]
    # resume a dropped SSE connection: only events after Last-Event-ID
    with client.stream("GET", f"/api/runs/{run['id']}/events", headers={"Last-Event-ID": "3"}) as s:
        ids = [int(line[4:]) for line in "".join(s.iter_text()).splitlines() if line.startswith("id: ")]
    assert ids[0] == 4
    m = client.get("/metrics").text
    assert 'horizon_runs{status="succeeded"} 1.0' in m
    assert "horizon_queue_depth" in m and "horizon_run_duration_seconds_count" in m
    assert 'horizon_llm_calls_total{agent="research",cache_hit="true"' in m
    assert "horizon_gate_results_total" in m
    rt.close()


def test_worker_with_s3_and_redis_serves_any_replica(tmp_path, use_runtime):
    """Production shape: API replica enqueues; a separate worker runtime executes; events fan out over Redis
    Streams; artefacts land in S3 and are downloaded through the API."""
    fakeredis = pytest.importorskip("fakeredis")
    moto = pytest.importorskip("moto")
    import boto3

    server = fakeredis.FakeServer()
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="horizon")
        kw = {"object_store": "s3", "s3_bucket": "horizon"}
        api_rt = runtime(tmp_path, redis_client=fakeredis.FakeRedis(server=server), s3_client=s3, **kw)
        worker_rt = build_runtime(
            settings(tmp_path, **kw), redis_client=fakeredis.FakeRedis(server=server), s3_client=s3
        )
        client = use_runtime(api_rt)
        assert client.get("/readyz").json()["backends"] == {
            "store": "sql:sqlite",
            "queue": "db",
            "object_store": "s3",
            "events": "redis",
        }
        run = client.post("/api/runs", json={"mode": "replay"}).json()
        with WorkerThread(worker_rt):
            with client.stream("GET", f"/api/runs/{run['id']}/events") as s:
                body = "".join(s.iter_text())
            wait_for(lambda: terminal(api_rt, run["id"]), 30)
        assert '"status": "succeeded"' in body.split("event: run_end")[1]
        keys = {o["Key"] for o in s3.list_objects_v2(Bucket="horizon")["Contents"]}
        assert f"runs/{run['id']}/deck.pptx" in keys and f"runs/{run['id']}/trace.html" in keys
        names = {a["name"] for a in api_rt.store.artifacts(run["id"])}
        assert {"deck.pptx", "slides.json", "manifest.json"} <= names
        deck = client.get(f"/api/runs/{run['id']}/files/deck.pptx")
        assert deck.status_code == 200 and deck.content[:2] == b"PK"
        assert "attachment" in deck.headers["content-disposition"]
        assert json.loads(client.get(f"/api/runs/{run['id']}/files/slides.json").content)
        assert not (tmp_path / "runs" / run["id"]).exists()  # nothing written locally by the worker
        with api_rt.engine.connect() as c:
            assert c.execute(db.jobs.select()).first()._mapping["status"] == "succeeded"
        api_rt.close()
        worker_rt.close()


CRASHING_WORKER = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    sys.path.insert(0, {tests!r})
    from runtime_support import runtime
    from horizon_rfp_agents.graph import Pipeline
    from horizon_rfp_agents.runtime.worker import Worker

    def die(self, st):
        os._exit(137)  # like SIGKILL / OOM-kill: no cleanup, no ack, lease left dangling

    Pipeline.qa_node = die
    rt = runtime(Path({tmp!r}), db={db!r})
    Worker(rt, 1, "doomed").run(install_signals=False, max_jobs=1)  # exits if it never reaches QA
    """
)


def kill_and_resume(tmp_path: Path, db_url: str = "sqlite") -> None:
    """Start a worker process that is hard-killed inside the QA node, then let another worker resume."""
    rt = runtime(tmp_path, db=db_url)
    run = rt.submit(load_rfp(), mode="replay")
    script = CRASHING_WORKER.format(tests=str(Path(__file__).parent), tmp=str(tmp_path), db=db_url)
    proc = subprocess.run([sys.executable, "-c", script], timeout=RUN_TIMEOUT_S, env=os.environ.copy())
    assert proc.returncode == 137
    assert rt.get(run["id"])["status"] == "running"  # the dead worker never acknowledged anything
    before = node_starts(rt, run["id"])
    assert before[-1] == "qa" and "write_slides" in before

    with WorkerThread(rt, worker_id="rescuer"):  # picks the job up once the 2s lease expires
        done = wait_for(lambda: terminal(rt, run["id"]))
    assert done["status"] == "succeeded" and done["attempt"] == 2
    resumed = [e for e in rt.store.events(run["id"]) if e["type"] == "run_resumed"]
    assert resumed[0]["data"]["after_node"] == "write_slides"
    assert after_resume(rt, run["id"])[0] == "qa"  # nothing before the crashed node ran again
    for node in ("intake", "research", "write_slides"):
        assert node_starts(rt, run["id"]).count(node) == 1
    seqs = [e["seq"] for e in rt.store.events(run["id"])]
    assert seqs == list(range(len(seqs)))  # one gap-free timeline across both workers
    manifest = json.loads((tmp_path / "runs" / run["id"] / "manifest.json").read_text())
    evs = rt.store.events(run["id"])
    cut = next(i for i, e in enumerate(evs) if e["type"] == "run_resumed")
    calls_before_crash = sum(1 for e in evs[:cut] if e["type"] == "llm_call")
    calls_after = sum(1 for e in evs[cut:] if e["type"] == "llm_call")
    assert calls_before_crash > 0
    assert manifest["cost"]["calls"] == calls_before_crash + calls_after  # ledger covers both attempts
    rt.close()


def test_worker_killed_mid_pipeline_resumes_from_last_completed_node(tmp_path):
    kill_and_resume(tmp_path)


def test_failed_attempt_retries_and_resumes_instead_of_restarting(tmp_path, monkeypatch):
    rt = runtime(tmp_path)
    original = Pipeline.write_slides
    calls = {"n": 0}

    def flaky(self, st):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("provider outage")
        return original(self, st)

    monkeypatch.setattr(Pipeline, "write_slides", flaky)
    run = rt.submit(load_rfp(), mode="replay")
    with WorkerThread(rt):
        done = wait_for(lambda: terminal(rt, run["id"]))
    assert done["status"] == "succeeded" and done["attempt"] == 2 and done["error"] is None
    types = [e["type"] for e in rt.store.events(run["id"])]
    assert types.count("run_retry") == 1 and types.count("run_end") == 1
    assert after_resume(rt, run["id"])[0] == "write_slides"
    assert node_starts(rt, run["id"]).count("research") == 1
    rt.close()


def test_non_retryable_failure_fails_once(tmp_path, monkeypatch):
    from horizon_rfp_agents.llm import ReplayMiss

    rt = runtime(tmp_path)

    def miss(self, st):
        raise ReplayMiss("no recorded response")

    monkeypatch.setattr(Pipeline, "research_node", miss)
    run = rt.submit(load_rfp(), mode="replay")
    with WorkerThread(rt):
        done = wait_for(lambda: terminal(rt, run["id"]))
    assert done["status"] == "failed" and "ReplayMiss" in done["error"] and done["attempt"] == 1
    end = rt.store.events(run["id"])[-1]
    assert end["type"] == "run_end" and end["data"]["status"] == "failed" and "traceback" in end["data"]
    rt.close()


def test_cancel_running_run_stops_at_next_node(tmp_path, monkeypatch):
    rt = runtime(tmp_path, db=None)  # inline queue: cancellation reaches the run immediately
    original = Pipeline.storyboard

    def cancel_midway(self, st):
        rt.cancel(self.bus.run_id)
        return original(self, st)

    monkeypatch.setattr(Pipeline, "storyboard", cancel_midway)
    run = rt.submit(load_rfp(), mode="replay")
    done = wait_for(lambda: terminal(rt, run["id"]))
    assert done["status"] == "cancelled"
    assert node_starts(rt, run["id"])[-1] == "storyboard"  # finished the node in hand, started nothing else
    assert rt.store.events(run["id"])[-1]["data"]["status"] == "cancelled"
    assert not (tmp_path / "runs" / run["id"] / "deck.pptx").exists()
    rt.close()


def test_cancel_via_worker_heartbeat(tmp_path, monkeypatch):
    rt = runtime(tmp_path, job_lease_s=0.6)  # heartbeat every 0.2s
    original = Pipeline.storyboard

    def cancel_and_wait(self, st):
        rt.cancel(self.bus.run_id)
        wait_for(lambda: rt.store.get_run(self.bus.run_id)["status"] == "running", 5)
        import time

        time.sleep(1.0)  # give the heartbeat a few ticks to deliver the cancellation
        return original(self, st)

    monkeypatch.setattr(Pipeline, "storyboard", cancel_and_wait)
    run = rt.submit(load_rfp(), mode="replay")
    with WorkerThread(rt):
        done = wait_for(lambda: terminal(rt, run["id"]))
    assert done["status"] == "cancelled"
    with rt.engine.connect() as c:
        assert c.execute(db.jobs.select()).first()._mapping["status"] == "cancelled"
    rt.close()


def test_graceful_shutdown_hands_unfinished_runs_back(tmp_path, monkeypatch):
    rt = runtime(tmp_path, worker_drain_s=0.3)
    release = threading.Event()
    original = Pipeline.research_node

    def slow(self, st):
        release.wait(RUN_TIMEOUT_S)
        return original(self, st)

    monkeypatch.setattr(Pipeline, "research_node", slow)
    run = rt.submit(load_rfp(), mode="replay")
    wt = WorkerThread(rt)
    with wt:
        wait_for(lambda: "research" in node_starts(rt, run["id"]))
    # __exit__ = SIGTERM path: stop claiming, drain 0.3s, then release the lease
    assert not wt.thread.is_alive()
    with rt.engine.connect() as c:
        job = c.execute(db.jobs.select()).first()._mapping
    assert (job["status"], job["attempts"], job["worker_id"]) == ("queued", 0, None)
    release.set()  # the abandoned attempt wakes up as a zombie...
    wt.worker._pool.shutdown(wait=True)
    types = [e["type"] for e in rt.store.events(run["id"])]
    assert "run_retry" not in types and "run_end" not in types  # ...and leaves the run to its next owner
    assert node_starts(rt, run["id"])[-1] == "research"
    rt.close()
