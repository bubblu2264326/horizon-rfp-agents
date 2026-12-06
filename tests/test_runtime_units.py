"""Runtime building blocks, without running the pipeline: settings, stores, object stores, queue, events,
auth, metrics, tracing and logging."""

from __future__ import annotations

import json
import logging
import threading
import time

import pytest

from horizon_rfp_agents.runtime import RuntimeSettings, build_runtime, db
from horizon_rfp_agents.runtime.auth import hash_key, new_key, parse_keys, tenant_for
from horizon_rfp_agents.runtime.eventstream import LocalFanout, PersistentEventBus, RedisFanout, follow
from horizon_rfp_agents.runtime.objectstore import LocalObjectStore, S3ObjectStore, key_for
from horizon_rfp_agents.runtime.queue import SqlQueue, backoff
from horizon_rfp_agents.runtime.store import (
    EventConflict,
    FileRunStore,
    LimitExceeded,
    Limits,
    RunExists,
    SqlRunStore,
)
from runtime_support import runtime, settings


def rec(rid: str, tenant: str = "default", status: str = "queued", mode: str = "live", **kw):
    return {
        "id": rid,
        "tenant_id": tenant,
        "kind": "base",
        "mode": mode,
        "status": status,
        "baseline": None,
        "created": kw.pop("created", time.time()),
        "finished": None,
        "error": None,
        "summary": kw.pop("summary", {}),
        **kw,
    }


# ------------------------------------------------------------------------------------------------ settings
def test_settings_default_to_zero_dependency_dev_mode():
    s = RuntimeSettings.from_env({})
    assert (s.database_url, s.queue, s.object_store, s.redis_url, s.log_format) == (
        None,
        "inline",
        "local",
        None,
        "text",
    )
    assert s.worker_concurrency == 2 and s.worker_metrics_port == 9100


def test_settings_switch_to_production_backends():
    s = RuntimeSettings.from_env(
        {
            "DATABASE_URL": "postgresql://u:p@db/h",
            "REDIS_URL": "redis://r:6379/0",
            "OBJECT_STORE": "s3",
            "S3_BUCKET": "decks",
            "HORIZON_WORKER_CONCURRENCY": "8",
            "LOG_FORMAT": "json",
        }
    )
    assert s.queue == "db" and s.object_store == "s3" and s.worker_concurrency == 8 and s.log_format == "json"
    assert not s.auto_migrate  # Postgres schema changes are an explicit `horizon migrate`
    assert RuntimeSettings.from_env({"DATABASE_URL": "sqlite:///x.db"}).auto_migrate
    with pytest.raises(ValueError):
        RuntimeSettings.from_env({"HORIZON_QUEUE": "db"})
    with pytest.raises(ValueError):
        RuntimeSettings.from_env({"OBJECT_STORE": "ftp"})


def test_database_url_normalisation():
    assert db.sqlalchemy_url("postgresql://u@h/d") == "postgresql+psycopg://u@h/d"
    assert db.sqlalchemy_url("postgres://u@h/d") == "postgresql+psycopg://u@h/d"
    assert db.libpq_url("postgresql+psycopg://u@h/d") == "postgresql://u@h/d"


# ------------------------------------------------------------------------------------------------ run stores
@pytest.fixture(params=["file", "sqlite"])
def store(request, tmp_path):
    if request.param == "file":
        return FileRunStore(tmp_path / "runs")
    eng = db.make_engine(f"sqlite:///{tmp_path}/h.db")
    db.migrate(eng)
    return SqlRunStore(eng)


def test_store_round_trip_and_tenant_scoping(store):
    store.create_run(rec("20260101-000000-base", created=1.0), {"rfp": {"x": 1}})
    store.create_run(rec("20260101-000001-base", tenant="acme", created=2.0), {"rfp": {"x": 2}})
    with pytest.raises(RunExists):
        store.create_run(rec("20260101-000000-base"), {})
    with pytest.raises(ValueError):
        store.create_run(rec("../evil"), {})
    assert store.get_run("20260101-000000-base")["tenant_id"] == "default"
    assert store.get_run("20260101-000001-base", "default") is None  # other tenant's run is invisible
    assert store.get_run("../../etc") is None
    assert [r["id"] for r in store.list_runs()] == ["20260101-000001-base", "20260101-000000-base"]
    assert [r["id"] for r in store.list_runs("acme")] == ["20260101-000001-base"]
    assert store.get_inputs("20260101-000001-base") == {"rfp": {"x": 2}}
    store.update_run("20260101-000000-base", status="succeeded", summary={"usd_paid": 0.5}, finished=3.0)
    r = store.get_run("20260101-000000-base")
    assert (r["status"], r["summary"]["usd_paid"], r["finished"]) == ("succeeded", 0.5, 3.0)
    assert store.counts_by_status() == {"succeeded": 1, "queued": 1}
    store.ping()


def test_store_event_log_is_ordered_and_resumable(store):
    store.create_run(rec("r1"), {})
    for i in range(3):
        store.append_event("r1", {"seq": i, "ts": 1.0, "type": "log", "node": "qa", "msg": f"m{i}", "data": {"i": i}})
    assert [e["msg"] for e in store.events("r1")] == ["m0", "m1", "m2"]
    assert [e["seq"] for e in store.events("r1", after=0)] == [1, 2]
    assert store.events("r1")[2]["data"] == {"i": 2}


def test_sql_event_log_fences_a_second_writer(tmp_path):
    eng = db.make_engine(f"sqlite:///{tmp_path}/h.db")
    db.migrate(eng)
    s = SqlRunStore(eng)
    s.create_run(rec("r1"), {})
    ev = {"seq": 0, "ts": 1.0, "type": "log", "node": None, "msg": "x", "data": {}}
    s.append_event("r1", ev)
    with pytest.raises(EventConflict):
        s.append_event("r1", ev)


def test_admission_limits(store):
    lim = Limits(max_concurrent=2, daily_budget_usd=3.0, reserve_usd=1.5, since=0.0)
    store.create_run(rec("a1", status="succeeded", summary={"usd_paid": 1.0}), {}, lim)
    store.create_run(rec("a2"), {}, lim)  # spent 1.0 + reserved 1.5 for this run = 2.5 <= 3
    with pytest.raises(LimitExceeded) as e:
        store.create_run(rec("a3"), {}, lim)  # 1.0 + 1.5 (a2 active) + 1.5 > 3
    assert e.value.reason == "budget"
    store.create_run(rec("a4", mode="replay"), {}, lim)  # replays cost nothing: only the concurrency cap applies
    with pytest.raises(LimitExceeded) as e:
        store.create_run(rec("a5", mode="replay"), {}, lim)
    assert e.value.reason == "concurrency"
    store.create_run(rec("b1", tenant="other"), {}, lim)  # limits are per tenant


def test_file_store_reads_legacy_runs(tmp_path):
    d = tmp_path / "20250101-000000-revised"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"cost": {"usd_paid": 0.1}, "final_gates": {"G1": True}}))
    r = FileRunStore(tmp_path).get_run(d.name)
    assert r["kind"] == "revised" and r["status"] == "succeeded" and r["summary"]["gates_passed"] == 1


def test_migrations_and_readiness_report_schema_state(tmp_path):
    eng = db.make_engine(f"sqlite:///{tmp_path}/h.db")
    with pytest.raises(RuntimeError, match="horizon migrate"):
        SqlRunStore(eng).ping()
    db.migrate(eng)
    cur, head = db.schema_status(eng)
    assert cur == head == "0001_initial"
    db.migrate(eng)  # idempotent


# ------------------------------------------------------------------------------------------------ object stores
def test_local_object_store_maps_to_run_folder(tmp_path):
    o = LocalObjectStore(tmp_path)
    o.put_bytes("r1/deck.pptx", b"pptx")
    assert (tmp_path / "r1" / "deck.pptx").read_bytes() == b"pptx"
    assert o.exists("r1/deck.pptx") and not o.exists("r1/nope.json")
    assert b"".join(o.iter_bytes("r1/deck.pptx")) == b"pptx"
    for bad in ("../x/deck.pptx", "r1/.env", "r1/a/b"):
        with pytest.raises(ValueError):
            o.put_bytes(bad, b"")
    with pytest.raises(ValueError):
        key_for("r1", "../secrets")


def test_s3_object_store_round_trip(tmp_path):
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="decks")
        o = S3ObjectStore("decks", prefix="runs", client=client)
        o.ping()
        f = tmp_path / "trace.html"
        f.write_text("<html>")
        o.put_file("r1/trace.html", f)
        o.put_bytes("r1/slides.json", b"[]")
        head = client.head_object(Bucket="decks", Key="runs/r1/trace.html")
        assert head["ContentType"] == "text/html"
        assert o.exists("r1/slides.json") and not o.exists("r1/gates.json")
        assert b"".join(o.iter_bytes("r1/trace.html")) == b"<html>"
        assert o.download("r1/slides.json", tmp_path / "dl" / "slides.json")
        assert (tmp_path / "dl" / "slides.json").read_bytes() == b"[]"
        assert o.local_path("r1/slides.json") is None


# ------------------------------------------------------------------------------------------------ queue
def test_backoff_is_exponential_with_jitter_and_capped():
    for attempt, base in ((1, 5.0), (2, 10.0), (3, 20.0)):
        d = backoff(attempt, 5.0, 300.0)
        assert base / 2 <= d <= base
    assert backoff(20, 5.0, 300.0) <= 300.0


@pytest.fixture
def rtq(tmp_path):
    rt = runtime(tmp_path, job_lease_s=0.5)
    yield rt
    rt.close()


def _job_row(rt, run_id):
    with rt.engine.connect() as c:
        return c.execute(db.jobs.select().where(db.jobs.c.run_id == run_id)).first()._mapping


def _new(rt, rid, tenant="default"):
    rt.store.create_run(rec(rid, tenant), {})
    rt.queue.enqueue(rid, tenant)


def test_queue_enqueue_is_idempotent_and_claims_once(rtq):
    q: SqlQueue = rtq.queue
    _new(rtq, "r1")
    q.enqueue("r1", "default")  # duplicate delivery request
    assert q.depth() == {"queued": 1, "running": 0}
    job = q.claim("w1")
    assert job and job.run_id == "r1" and job.attempts == 1 and not job.expired
    assert q.claim("w2") is None
    assert q.depth() == {"queued": 0, "running": 1}
    assert q.finish(job, "succeeded")
    assert _job_row(rtq, "r1")["status"] == "succeeded"


def test_concurrent_claims_never_hand_out_a_job_twice(rtq):
    for i in range(12):
        _new(rtq, f"r{i:02d}")
    got: list[str] = []
    lock = threading.Lock()

    def claimer(wid: str) -> None:
        while True:
            j = rtq.queue.claim(wid)
            if j is None:
                if rtq.queue.depth()["queued"] == 0:
                    return
                continue
            with lock:
                got.append(j.run_id)

    ts = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    assert sorted(got) == [f"r{i:02d}" for i in range(12)]


def test_expired_lease_is_reclaimed_and_old_owner_is_fenced(rtq):
    q: SqlQueue = rtq.queue
    _new(rtq, "r1")
    j1 = q.claim("w1")
    assert q.heartbeat(j1) == (True, False)
    time.sleep(0.6)  # lease (0.5s) expires: w1 "crashed"
    j2 = q.claim("w2")
    assert j2 and j2.expired and j2.attempts == 2
    assert q.heartbeat(j1) == (False, False)  # w1 is told it lost the job
    assert not q.finish(j1, "succeeded")  # and cannot ack it
    assert q.finish(j2, "succeeded")


def test_retry_backs_off_then_dead_letters_after_max_attempts(tmp_path):
    rt = runtime(tmp_path, job_lease_s=0.2, job_max_attempts=2, job_backoff_s=0.3, job_backoff_max_s=0.3)
    q: SqlQueue = rt.queue
    _new(rt, "r1")
    j = q.claim("w")
    delay = q.retry(j, "boom")
    assert 0.15 <= delay <= 0.3
    assert q.claim("w") is None  # not before run_after
    time.sleep(delay + 0.05)
    j = q.claim("w")
    assert j.attempts == 2 and _job_row(rt, "r1")["last_error"] == "boom"
    time.sleep(0.3)  # lease lapses on the final attempt
    dead = q.claim("w")
    assert dead.exhausted and _job_row(rt, "r1")["status"] == "dead"
    rt.fail_dead(dead, "gave up")
    assert rt.get("r1")["status"] == "failed"
    assert rt.store.events("r1")[-1]["type"] == "run_end"
    rt.close()


def test_release_returns_job_without_spending_an_attempt(rtq):
    _new(rtq, "r1")
    j = rtq.queue.claim("w")
    rtq.queue.release(j)
    row = _job_row(rtq, "r1")
    assert (row["status"], row["attempts"], row["worker_id"]) == ("queued", 0, None)


def test_cancel_queued_and_running_jobs(rtq):
    _new(rtq, "r1")
    _new(rtq, "r2")
    out = rtq.cancel("r1")
    assert out["status"] == "cancelled"
    assert [e["type"] for e in rtq.store.events("r1")] == ["run_end"]
    j = rtq.queue.claim("w")
    assert j.run_id == "r2"  # the cancelled job is never handed out
    rtq.store.update_run("r2", status="running")
    assert rtq.queue.request_cancel("r2") == "requested"
    assert rtq.queue.heartbeat(j) == (True, True)  # the worker learns on its next heartbeat
    assert rtq.cancel("missing") is None


def test_executor_acknowledges_finished_runs_without_rerunning(rtq):
    from horizon_rfp_agents.runtime.queue import Job

    rtq.store.create_run(rec("done", status="succeeded"), {})
    assert rtq.execute(Job(1, "done", "default", 2, 3), threading.Event()) == "skipped"


# ------------------------------------------------------------------------------------------------ events
def test_persistent_bus_continues_numbering_after_restart(tmp_path):
    s = FileRunStore(tmp_path)
    s.create_run(rec("r1"), {})
    fan = LocalFanout()
    bus = PersistentEventBus("r1", s, fan)
    bus.emit("log", "intake", "a")
    bus.emit("log", "intake", "b")
    bus2 = PersistentEventBus("r1", s, fan)  # e.g. a new worker resuming the run
    assert bus2.emit("run_resumed")["seq"] == 2
    assert [e["seq"] for e in s.events("r1")] == [0, 1, 2]
    assert len(bus2.events) == 3


def test_follow_streams_live_events_then_stops_at_run_end(tmp_path):
    s = FileRunStore(tmp_path)
    s.create_run(rec("r1"), {})
    fan = LocalFanout()
    bus = PersistentEventBus("r1", s, fan)
    bus.emit("run_start")
    got: list = []
    t = threading.Thread(target=lambda: got.extend(follow(s, fan, "r1", after=-1, heartbeat_s=0.05)))
    t.start()
    time.sleep(0.15)
    bus.emit("log", "qa", "live")
    bus.emit("run_end", None, "done", status="succeeded")
    t.join(timeout=10)
    msgs = [e["type"] for e in got if e]
    assert msgs == ["run_start", "log", "run_end"]
    assert None in got  # keep-alive ticks while idle


def test_redis_streams_fanout_wakes_followers_across_runtimes(tmp_path):
    fakeredis = pytest.importorskip("fakeredis")
    server = fakeredis.FakeServer()
    writer = runtime(tmp_path, redis_client=fakeredis.FakeRedis(server=server))
    reader = build_runtime(settings(tmp_path), redis_client=fakeredis.FakeRedis(server=server))  # another replica
    assert reader.fanout.kind == "redis"
    writer.store.create_run(rec("r1"), {})
    bus = PersistentEventBus("r1", writer.store, writer.fanout)
    bus.emit("run_start")
    r: RedisFanout = reader.fanout
    assert r.wait("r1", -1, 0.1) is True  # seq 0 is newer than "nothing"
    assert r.wait("r1", 0, 0.1) is False  # nothing after seq 0 yet
    got: list = []
    t = threading.Thread(target=lambda: got.extend(e for e in reader.follow("r1", 0, heartbeat_s=5) if e))
    t.start()
    time.sleep(0.2)
    bus.emit("log", "qa", "hello from the worker")
    bus.emit("run_end", None, "done", status="succeeded")
    t.join(timeout=10)
    assert [e["seq"] for e in got] == [1, 2]
    entries = writer.fanout.r.xrange(RedisFanout.key("r1"))
    assert [eid.decode() if isinstance(eid, bytes) else eid for eid, _ in entries] == ["0-1", "0-2", "0-3"]
    writer.close()
    reader.close()


# ------------------------------------------------------------------------------------------------ auth
def test_api_keys_are_configured_as_hashes_per_tenant():
    key, entry = new_key("acme")
    keys = parse_keys(f"{entry}, {hash_key('k2')}")
    assert tenant_for(key, keys) == "acme"
    assert tenant_for("k2", keys) == "default"
    assert tenant_for("wrong", keys) is None and tenant_for(None, keys) is None
    assert key not in entry
    with pytest.raises(ValueError):
        parse_keys("acme:not-a-hash")


# ------------------------------------------------------------------------------------------------ observability
def test_metrics_from_events():
    from prometheus_client import REGISTRY

    from horizon_rfp_agents.runtime import metrics

    def val(name, labels):
        return REGISTRY.get_sample_value(name, labels) or 0.0

    lbl = {"provider": "deepseek", "model": "m-test", "agent": "strategy"}
    before = val("horizon_llm_cost_usd_total", lbl)
    metrics.observe_event(
        {
            "type": "llm_call",
            "node": "strategy",
            "data": {"provider": "deepseek", "model": "m-test", "input_tokens": 100, "output_tokens": 20, "usd": 0.01},
        }
    )
    assert val("horizon_llm_cost_usd_total", lbl) == pytest.approx(before + 0.01)
    tok = {"provider": "deepseek", "model": "m-test", "direction": "output"}
    assert val("horizon_llm_tokens_total", tok) >= 20
    g = {"gate": "GX", "result": "passed"}
    b = val("horizon_gate_results_total", g)
    metrics.observe_event({"type": "log", "node": "qa", "data": {"gates": [{"gate": "GX", "passed": True}]}})
    assert val("horizon_gate_results_total", g) == b + 1


def test_tracer_builds_node_and_genai_spans():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from horizon_rfp_agents.runtime.tracing import RunTracer

    exp = InMemorySpanExporter()
    tp = TracerProvider()
    tp.add_span_processor(SimpleSpanProcessor(exp))
    t = RunTracer("r1", "acme", tracer=tp.get_tracer("test"))
    t.start()
    now = time.time()
    t({"type": "node_start", "node": "research", "ts": now, "data": {"agent": "research"}})
    t(
        {
            "type": "llm_call",
            "node": "research",
            "ts": now + 1,
            "data": {"provider": "gemini", "model": "g-1", "input_tokens": 7, "output_tokens": 3, "latency_s": 0.5},
        }
    )
    t({"type": "node_end", "node": "research", "ts": now + 2, "data": {}})
    t.end("succeeded")
    spans = {s.name: s for s in exp.get_finished_spans()}
    assert set(spans) == {"horizon.run", "graph.node research", "chat g-1"}
    chat, node, run = spans["chat g-1"], spans["graph.node research"], spans["horizon.run"]
    assert chat.parent.span_id == node.context.span_id and node.parent.span_id == run.context.span_id
    assert chat.attributes["gen_ai.provider.name"] == "gcp.gemini"
    assert chat.attributes["gen_ai.usage.input_tokens"] == 7 and chat.attributes["gen_ai.operation.name"] == "chat"
    assert run.attributes["horizon.tenant_id"] == "acme"


def test_json_logs_carry_run_and_tenant_ids(capsys):
    from horizon_rfp_agents.runtime.logs import log_context, setup_logging

    setup_logging("json", "INFO")
    try:
        with log_context(run_id="r42", tenant_id="acme"):
            logging.getLogger("horizon.test").info("hello %s", "world", extra={"attempt": 2})
        line = capsys.readouterr().err.strip().splitlines()[-1]
        out = json.loads(line)
        assert out["msg"] == "hello world" and out["run_id"] == "r42" and out["tenant_id"] == "acme"
        assert out["attempt"] == 2 and out["level"] == "info"
    finally:
        setup_logging("text", "WARNING")
