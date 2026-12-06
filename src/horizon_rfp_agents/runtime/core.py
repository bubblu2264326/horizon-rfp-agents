"""The runtime container: wires store, object store, queue and fan-out from `RuntimeSettings`.

DATABASE_URL unset        -> FileRunStore (runs/<id>/), inline queue (runs execute in the API process)
DATABASE_URL=postgresql:// -> SqlRunStore + SqlQueue (`horizon worker` processes execute runs)
DATABASE_URL=sqlite:///    -> same as Postgres, on one host (dev/tests)
REDIS_URL                 -> Redis Streams event fan-out (else in-process, or DB polling with workers)
OBJECT_STORE=s3           -> artefacts in S3/MinIO (else the local runs/ folder)
"""

from __future__ import annotations

import contextlib
import importlib
import inspect
import logging
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import db
from .eventstream import Fanout, LocalFanout, PollingFanout, RedisFanout, append_event, follow
from .executor import Outcome, execute_run, scratch_dir
from .objectstore import LocalObjectStore, ObjectStore, S3ObjectStore, file_meta, key_for
from .queue import InlineQueue, Job, SqlQueue
from .settings import DEFAULT_TENANT, RuntimeSettings
from .store import ACTIVE, TERMINAL, FileRunStore, Limits, RunExists, RunStore, SqlRunStore, public

log = logging.getLogger("horizon.runtime")


def default_runs_root() -> Path:
    # Resolved on every call so tests (and the legacy service module) can repoint it.
    return importlib.import_module("horizon_rfp_agents.service").RUNS


def checkpoint_serde():
    """LangGraph serializer for our state. Pydantic models/enums/dataclasses from this package are
    allow-listed for msgpack; the business-case engine (a plain object) falls back to pickle. The
    checkpoint tables are written only by our own workers, the same trust boundary as the runs table."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    import horizon_rfp_agents.graph  # noqa: F401  (loads every state type)

    allowed: set[type] = set()
    for name, mod in list(sys.modules.items()):
        if not name.startswith("horizon_rfp_agents") or mod is None:
            continue
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ == name and (issubclass(obj, (BaseModel, Enum)) or is_dataclass(obj)):
                allowed.add(obj)
    return JsonPlusSerializer(pickle_fallback=True, allowed_msgpack_modules=sorted(allowed, key=str))


@dataclass
class Runtime:
    settings: RuntimeSettings
    store: RunStore
    objects: ObjectStore
    fanout: Fanout
    engine: Any = None
    queue: Any = None
    runs_root: Callable[[], Path] = default_runs_root

    _pg_setup_done = False

    # ------------------------------------------------------------------ submit / query
    def submit(
        self,
        rfp: Any,
        kind: str = "base",
        mode: str = "live",
        baseline: str | None = None,
        tenant_id: str = DEFAULT_TENANT,
        files: dict[str, bytes] | None = None,
        enforce_limits: bool = True,
        require_approval: bool | None = None,
    ) -> dict[str, Any]:
        """Create the run record (admission-checked), store its inputs, enqueue it. Returns the run."""
        from ..config import SETTINGS
        from ..service import new_run_id

        s = self.settings
        limits = None
        if enforce_limits:
            midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            limits = Limits(s.tenant_max_concurrent, s.tenant_daily_budget_usd, SETTINGS.run_budget_usd, midnight)
        rec = {
            "id": new_run_id(kind),
            "tenant_id": tenant_id,
            "kind": kind,
            "mode": mode,
            "status": "queued",
            "baseline": baseline,
            "created": time.time(),
            "finished": None,
            "error": None,
            "summary": {},
        }
        inputs = {"rfp": rfp.model_dump(mode="json")}
        if require_approval is not None:  # human release gate (compliance.approval); None = env default
            inputs["require_approval"] = require_approval
        transactional = isinstance(self.queue, SqlQueue)  # run row + job row commit together
        for _ in range(5):
            try:
                self.store.create_run(rec, inputs, limits, self.queue.new_job() if transactional else None)
                break
            except RunExists:  # two submissions in the same second (or replicas): disambiguate
                rec["id"] = f"{new_run_id(kind)}-{secrets.token_hex(2)}"
        else:  # pragma: no cover
            raise RuntimeError("could not allocate a run id")
        for name, data in (files or {}).items():
            self.objects.put_bytes(key_for(rec["id"], name), data)
        if not transactional:
            self.queue.enqueue(rec["id"], tenant_id)
        log.info("run %s enqueued", rec["id"], extra={"run_id": rec["id"], "tenant_id": tenant_id})
        return public(self.store.get_run(rec["id"]) or rec)

    def get(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        r = self.store.get_run(run_id, tenant_id)
        return public(r) if r else None

    def list(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        return [public(r) for r in self.store.list_runs(tenant_id)]

    def cancel(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        r = self.store.get_run(run_id, tenant_id)
        if r is None:
            return None
        if r["status"] in TERMINAL:
            return public(r)
        res = self.queue.request_cancel(run_id)
        if res in ("cancelled", "missing") and r["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", finished=time.time(), error="cancelled")
            append_event(self.store, self.fanout, run_id, "run_end", "run cancelled", status="cancelled")
        return public(self.store.get_run(run_id) or r)

    def follow(self, run_id: str, after: int = -1, heartbeat_s: float = 10.0, stop: threading.Event | None = None):
        return follow(self.store, self.fanout, run_id, after, heartbeat_s, stop)

    # ------------------------------------------------------------------ artefacts
    def artifact_path(self, run_id: str, name: str) -> Path | None:
        return self.objects.local_path(key_for(run_id, name))

    def artifact_exists(self, run_id: str, name: str) -> bool:
        return self.objects.exists(key_for(run_id, name))

    def artifact_stream(self, run_id: str, name: str) -> Iterator[bytes]:
        return self.objects.iter_bytes(key_for(run_id, name))

    def workdir(self, run_id: str) -> tuple[Path, Path | None]:
        """Where the pipeline writes its outputs: the run folder itself (local store) or a scratch dir."""
        if isinstance(self.objects, LocalObjectStore):
            d = self.objects.run_dir(run_id)
            d.mkdir(parents=True, exist_ok=True)
            return d, None
        tmp = scratch_dir()
        d = tmp / run_id
        d.mkdir()
        return d, tmp

    def materialize_baseline(self, baseline: str | None, scratch: Path) -> Path | None:
        """A local folder holding the baseline run's slides.json / rfp.json (for the change report)."""
        if not baseline:
            return None
        if isinstance(self.objects, LocalObjectStore):
            d = self.objects.run_dir(baseline)
            return d if d.is_dir() else None
        d = scratch / baseline
        got = [self.objects.download(key_for(baseline, n), d / n) for n in ("slides.json", "rfp.json", "locks.json")]
        return d if any(got) else None

    def publish_artifacts(self, run_id: str, workdir: Path) -> None:
        for p in sorted(workdir.iterdir()):
            if p.is_file() and not p.name.startswith("."):
                key = key_for(run_id, p.name)
                self.objects.put_file(key, p)
                self.store.record_artifact(run_id, file_meta(p, key))

    @contextlib.contextmanager
    def run_files(self, run_id: str, names: list[str], write_back: bool = True) -> Iterator[Path]:
        """A local folder holding the named run files, for code that works on paths (compliance, approval).

        Local store: the run folder itself. Object storage: a scratch copy, whose changed or new files are
        uploaded again on exit when `write_back` is set."""
        if isinstance(self.objects, LocalObjectStore):
            yield self.objects.run_dir(run_id)
            return
        tmp = scratch_dir()
        d = tmp / run_id
        d.mkdir()
        try:
            before = {}
            for n in names:
                if self.objects.download(key_for(run_id, n), d / n):
                    before[n] = (d / n).read_bytes()
            yield d
            if write_back:
                for p in sorted(d.iterdir()):
                    if p.is_file() and p.read_bytes() != before.get(p.name):
                        key = key_for(run_id, p.name)
                        self.objects.put_file(key, p)
                        self.store.record_artifact(run_id, file_meta(p, key))
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)

    def mark_latest(self, run_id: str) -> None:
        if isinstance(self.objects, LocalObjectStore):  # the CLI's `revise` reads runs/LATEST
            (self.objects.root / "LATEST").write_text(run_id)

    # ------------------------------------------------------------------ execution
    @contextlib.contextmanager
    def checkpointer(self) -> Iterator[Any]:
        if not self.settings.checkpoints:
            yield None
            return
        url = self.settings.database_url
        if url and not self.settings.is_sqlite:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg.rows import dict_row

            with psycopg.Connection.connect(
                db.libpq_url(url), autocommit=True, prepare_threshold=0, row_factory=dict_row
            ) as conn:
                saver = PostgresSaver(conn, serde=checkpoint_serde())
                if not Runtime._pg_setup_done:
                    saver.setup()
                    Runtime._pg_setup_done = True
                yield saver
            return
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = (db.sqlite_path(url) if url else None) or (self.runs_root() / ".checkpoints.sqlite")
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            saver = SqliteSaver(conn, serde=checkpoint_serde())
            saver.setup()
            yield saver
        finally:
            conn.close()

    def execute(self, job: Job, cancel: threading.Event, lost: threading.Event | None = None) -> Outcome:
        return execute_run(self, job, cancel, lost)

    def fail_dead(self, job: Job, reason: str) -> None:
        """Dead-letter: the job's lease expired on its last attempt (the worker keeps dying)."""
        r = self.store.get_run(job.run_id)
        if r is None or r["status"] in TERMINAL:
            return
        finished = time.time()
        self.store.update_run(job.run_id, status="failed", error=reason, finished=finished)
        append_event(
            self.store, self.fanout, job.run_id, "run_end", f"run failed: {reason}", status="failed", error=reason
        )
        from . import metrics

        metrics.observe_run_end("failed", finished - (r.get("started") or r["created"]))

    def recover_inline(self) -> int:
        """Inline mode: re-enqueue runs that were queued/running when the API process stopped. They resume
        from their checkpoints. (With a DB queue, expired leases do this instead.)"""
        if not isinstance(self.queue, InlineQueue):
            return 0
        n = 0
        for r in self.store.list_runs():
            if r["status"] in ACTIVE and self.store.get_inputs(r["id"]):
                self.queue.enqueue(r["id"], r.get("tenant_id") or DEFAULT_TENANT)
                n += 1
        if n:
            log.info("re-enqueued %d unfinished run(s) after restart", n)
        return n

    # ------------------------------------------------------------------ health
    def readiness(self) -> dict[str, Any]:
        checks: dict[str, Any] = {}
        for name, fn in (
            ("store", self.store.ping),
            ("queue", self.queue.ping),
            ("object_store", self.objects.ping),
            ("events", self.fanout.ping),
        ):
            try:
                fn()
                checks[name] = "ok"
            except Exception as e:
                checks[name] = f"error: {type(e).__name__}: {e}"[:300]
        return {"ok": all(v == "ok" for v in checks.values()), "checks": checks, "backends": self.backends()}

    def backends(self) -> dict[str, str]:
        return {
            "store": "sql:" + self.engine.dialect.name if self.engine is not None else "file",
            "queue": self.queue.kind,
            "object_store": self.objects.kind,
            "events": self.fanout.kind,
        }

    def close(self) -> None:
        if isinstance(self.queue, InlineQueue):
            self.queue.shutdown(wait=False)
        if self.engine is not None:
            self.engine.dispose()


def build_runtime(
    settings: RuntimeSettings | None = None,
    runs_root: Callable[[], Path] | Path | None = None,
    redis_client: Any = None,
    s3_client: Any = None,
) -> Runtime:
    s = settings or RuntimeSettings.from_env()
    if runs_root is None:
        root: Callable[[], Path] = (lambda: s.runs_dir) if s.runs_dir else default_runs_root  # type: ignore[assignment,return-value]
    elif callable(runs_root):
        root = runs_root
    else:
        fixed = Path(runs_root)
        root = lambda: fixed

    engine = None
    if s.database_url:
        engine = db.make_engine(s.database_url)
        if s.auto_migrate:
            db.migrate(engine)
        store: RunStore = SqlRunStore(engine)
    else:
        store = FileRunStore(root)

    if s.object_store == "s3":
        objects: ObjectStore = S3ObjectStore(s.s3_bucket or "", s.s3_endpoint_url, s.s3_prefix, s.s3_region, s3_client)
    else:
        objects = LocalObjectStore(root)

    if s.redis_url or redis_client is not None:
        fanout: Fanout = RedisFanout(s.redis_url, client=redis_client)
    elif s.queue == "inline":
        fanout = LocalFanout()
    else:
        fanout = PollingFanout(s.event_poll_s)

    rt = Runtime(settings=s, store=store, objects=objects, fanout=fanout, engine=engine, runs_root=root)
    if s.queue == "db":
        rt.queue = SqlQueue(engine, s)
    else:

        def handler(job: Job, cancel: threading.Event) -> str:
            out = rt.execute(job, cancel)
            return "retry" if out == "retry" else out

        rt.queue = InlineQueue(s, handler)
    return rt
