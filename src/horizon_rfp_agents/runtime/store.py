"""Run storage: run records, the ordered per-run event log and artefact metadata.

Two backends behind one interface:

* `FileRunStore`  - the original `runs/<id>/` layout (status.json, events.jsonl, inputs.json). Dev default;
  also reads runs written before this module existed, so old history keeps working.
* `SqlRunStore`   - Postgres in production (SQLite for single-host dev/tests): `runs`, `run_events`
  (primary key (run_id, seq), so a second writer for the same sequence number is rejected) and `artifacts`.

Large artefact bytes never go here; they live in the object store (`objectstore.py`).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from . import db
from .settings import DEFAULT_TENANT

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "awaiting_approval", "rejected"})
ACTIVE = frozenset({"queued", "running"})
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
PUBLIC_FIELDS = ("id", "kind", "mode", "status", "baseline", "created", "finished", "error", "summary")


class RunExists(Exception):
    pass


class EventConflict(Exception):
    """Another writer already stored this sequence number: this process no longer owns the run."""


class LimitExceeded(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Limits:
    """Admission control evaluated atomically with run creation (see limits.py)."""

    max_concurrent: int
    daily_budget_usd: float
    reserve_usd: float  # worst-case spend booked for each active (not yet finished) run
    since: float  # start of the budget window (UTC midnight)


def valid_run_id(run_id: str) -> bool:
    return bool(RUN_ID.match(run_id)) and ".." not in run_id


def public(rec: dict[str, Any]) -> dict[str, Any]:
    """The API shape of a run: the original fields plus tenant/attempt bookkeeping."""
    out = {k: rec.get(k) for k in PUBLIC_FIELDS}
    out["summary"] = out["summary"] or {}
    out["tenant_id"] = rec.get("tenant_id") or DEFAULT_TENANT
    for k in ("started", "attempt"):
        if rec.get(k) is not None:
            out[k] = rec[k]
    return out


def _spend(rows: list[dict[str, Any]], limits: Limits) -> float:
    spent = 0.0
    for r in rows:
        if r["status"] in ACTIVE:
            spent += 0.0 if r.get("mode") == "replay" else limits.reserve_usd
        else:
            spent += float((r.get("summary") or {}).get("usd_paid") or 0.0)
    return spent


def check_limits(rows: list[dict[str, Any]], limits: Limits, mode: str) -> None:
    """`rows`: this tenant's runs created since `limits.since` plus all its active runs."""
    active = sum(1 for r in rows if r["status"] in ACTIVE)
    if active >= limits.max_concurrent:
        raise LimitExceeded(
            "concurrency", f"tenant already has {active} active run(s); limit is {limits.max_concurrent}"
        )
    need = 0.0 if mode == "replay" else limits.reserve_usd
    spent = _spend(rows, limits)
    if spent + need > limits.daily_budget_usd:
        raise LimitExceeded(
            "budget",
            f"daily budget ${limits.daily_budget_usd:.2f} would be exceeded "
            f"(spent or reserved ${spent:.2f}, this run reserves ${need:.2f})",
        )


class RunStore(Protocol):
    def create_run(
        self,
        rec: dict[str, Any],
        inputs: dict[str, Any],
        limits: Limits | None = None,
        job: dict[str, Any] | None = None,
    ) -> None: ...
    def get_run(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None: ...
    def get_inputs(self, run_id: str) -> dict[str, Any] | None: ...
    def list_runs(self, tenant_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]: ...
    def update_run(self, run_id: str, **fields: Any) -> None: ...
    def append_event(self, run_id: str, ev: dict[str, Any]) -> None: ...
    def events(self, run_id: str, after: int = -1) -> list[dict[str, Any]]: ...
    def record_artifact(self, run_id: str, meta: dict[str, Any]) -> None: ...
    def artifacts(self, run_id: str) -> list[dict[str, Any]]: ...
    def counts_by_status(self) -> dict[str, int]: ...
    def ping(self) -> None: ...


# --------------------------------------------------------------------------------------------- filesystem
def _headline(run_dir: Path) -> dict[str, Any]:
    f = run_dir / "slides.json"
    if not f.exists():
        return {}
    slides = json.loads(f.read_text())
    if not slides:
        return {}
    return {"slides": len(slides), "headline": slides[0].get("title"), "ask": slides[0].get("takeaway")}


def _client(run_dir: Path) -> dict[str, Any]:
    """The client the proposal is for (from the run's own brief), so lists can tell proposals apart."""
    f = run_dir / "rfp.json"
    try:
        name = json.loads(f.read_text()).get("client") if f.exists() else None
    except (json.JSONDecodeError, OSError):
        name = None
    return {"client": name} if name else {}


def _atomic_write(path: Path, data: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(data)
    os.replace(tmp, path)


class FileRunStore:
    """`runs/<id>/` on local disk. Single-host only: there is no cross-process locking."""

    def __init__(self, root: Path | Callable[[], Path]):
        self._root = root if callable(root) else (lambda: root)
        self._lock = threading.RLock()

    @property
    def root(self) -> Path:
        return Path(self._root())

    def _dir(self, run_id: str) -> Path | None:
        if not valid_run_id(run_id):
            return None
        return self.root / run_id

    def create_run(
        self,
        rec: dict[str, Any],
        inputs: dict[str, Any],
        limits: Limits | None = None,
        job: dict[str, Any] | None = None,
    ) -> None:
        if job is not None:
            raise ValueError("the filesystem store has no job table; use the inline queue")
        d = self._dir(rec["id"])
        if d is None:
            raise ValueError(f"invalid run id {rec['id']!r}")
        with self._lock:
            if limits:
                tenant = rec.get("tenant_id") or DEFAULT_TENANT
                rows = [
                    r
                    for r in self.list_runs(tenant)
                    if r["status"] in ACTIVE or (r.get("created") or 0) >= limits.since
                ]
                check_limits(rows, limits, rec.get("mode", "live"))
            self.root.mkdir(parents=True, exist_ok=True)
            try:
                d.mkdir()
            except FileExistsError as e:
                raise RunExists(rec["id"]) from e
            (d / "inputs.json").write_text(json.dumps(inputs, default=str))
            (d / "events.jsonl").touch()
            _atomic_write(d / "status.json", json.dumps({**rec, "updated": time.time()}, indent=1, default=str))

    def get_run(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        d = self._dir(run_id)
        if d is None or not d.is_dir():
            return None
        rec = self._read(d)
        if rec is None:
            return None
        if tenant_id is not None and (rec.get("tenant_id") or DEFAULT_TENANT) != tenant_id:
            return None
        return rec

    def _read(self, d: Path) -> dict[str, Any] | None:
        f = d / "status.json"
        if f.exists():
            try:
                status = json.loads(f.read_text())
            except json.JSONDecodeError:
                return None
            status.setdefault("tenant_id", DEFAULT_TENANT)
            summary = status.get("summary") or {}
            if status.get("status") == "succeeded" and not summary.get("headline"):
                summary.update(_headline(d))  # runs saved before headlines were recorded
                man = d / "manifest.json"
                if man.exists():
                    summary.setdefault("revision_note", json.loads(man.read_text()).get("revision_note"))
            if not summary.get("client"):
                summary.update(_client(d))
            status["summary"] = summary
            return status
        m = d / "manifest.json"
        if m.exists():  # runs made before status.json existed (CLI history)
            from ..service import summarize

            man = json.loads(m.read_text())
            mtime = d.stat().st_mtime
            return {
                "id": d.name,
                "tenant_id": DEFAULT_TENANT,
                "kind": "revised" if "revised" in d.name else "base",
                "mode": "live",
                "status": "succeeded",
                "baseline": None,
                "created": mtime,
                "finished": mtime,
                "error": None,
                "summary": summarize(man, d),
            }
        return None

    def get_inputs(self, run_id: str) -> dict[str, Any] | None:
        d = self._dir(run_id)
        f = d / "inputs.json" if d else None
        return json.loads(f.read_text()) if f and f.exists() else None

    def list_runs(self, tenant_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        root = self.root
        if not root.is_dir():
            return []
        out = []
        for d in sorted(root.iterdir(), reverse=True):
            if not d.is_dir() or d.name.startswith("."):
                continue
            r = self.get_run(d.name, tenant_id)
            if r:
                out.append(r)
                if len(out) >= limit:
                    break
        return out

    def update_run(self, run_id: str, **fields: Any) -> None:
        d = self._dir(run_id)
        if d is None:
            raise KeyError(run_id)
        with self._lock:
            f = d / "status.json"
            rec = json.loads(f.read_text()) if f.exists() else {"id": run_id}
            rec.update(fields, updated=time.time())
            _atomic_write(f, json.dumps(rec, indent=1, default=str))

    def append_event(self, run_id: str, ev: dict[str, Any]) -> None:
        d = self._dir(run_id)
        if d is None:
            raise KeyError(run_id)
        with self._lock, (d / "events.jsonl").open("a") as f:
            f.write(json.dumps(ev, default=str) + "\n")

    def events(self, run_id: str, after: int = -1) -> list[dict[str, Any]]:
        d = self._dir(run_id)
        f = d / "events.jsonl" if d else None
        if not f or not f.exists():
            return []
        out = []
        for line in f.read_text().splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:  # torn final line after a hard crash
                continue
            if ev["seq"] > after:
                out.append(ev)
        return out

    def record_artifact(self, run_id: str, meta: dict[str, Any]) -> None:
        return None  # the run folder is the artefact index

    def artifacts(self, run_id: str) -> list[dict[str, Any]]:
        d = self._dir(run_id)
        if d is None or not d.is_dir():
            return []
        return [
            {"name": p.name, "size": p.stat().st_size, "key": f"{run_id}/{p.name}"}
            for p in sorted(d.iterdir())
            if p.is_file() and not p.name.startswith(".")
        ]

    def counts_by_status(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.list_runs(limit=100_000):
            out[r["status"]] = out.get(r["status"], 0) + 1
        return out

    def ping(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if not os.access(self.root, os.W_OK):
            raise OSError(f"{self.root} is not writable")


# --------------------------------------------------------------------------------------------- SQL
def _row(r: Any) -> dict[str, Any]:
    return dict(r._mapping)


class SqlRunStore:
    """Postgres (or SQLite) via SQLAlchemy Core. Safe for many API replicas and workers."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self._pg = engine.dialect.name == "postgresql"

    def create_run(
        self,
        rec: dict[str, Any],
        inputs: dict[str, Any],
        limits: Limits | None = None,
        job: dict[str, Any] | None = None,
    ) -> None:
        """Insert the run - and, if given, its queue job - in one transaction, after the admission check."""
        if not valid_run_id(rec["id"]):
            raise ValueError(f"invalid run id {rec['id']!r}")
        now = time.time()
        row = {
            "id": rec["id"],
            "tenant_id": rec.get("tenant_id") or DEFAULT_TENANT,
            "kind": rec["kind"],
            "mode": rec["mode"],
            "status": rec.get("status", "queued"),
            "baseline": rec.get("baseline"),
            "created": rec.get("created") or now,
            "updated": now,
            "attempt": 0,
            "summary": rec.get("summary") or {},
            "inputs": inputs,
        }
        try:
            with self.engine.begin() as c:
                if limits:
                    if self._pg:  # serialise admission per tenant across API replicas
                        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:t))"), {"t": row["tenant_id"]})
                    t = db.runs.c
                    rows = c.execute(
                        select(t.status, t.mode, t.summary, t.created).where(
                            t.tenant_id == row["tenant_id"],
                            (t.created >= limits.since) | t.status.in_(ACTIVE),
                        )
                    ).all()
                    check_limits([_row(r) for r in rows], limits, row["mode"])
                c.execute(insert(db.runs).values(**row))
                if job is not None:
                    c.execute(insert(db.jobs).values(**job, run_id=row["id"], tenant_id=row["tenant_id"]))
        except IntegrityError as e:
            raise RunExists(rec["id"]) from e

    def get_run(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        t = db.runs.c
        q = select(*[c for c in db.runs.c if c.name != "inputs"]).where(t.id == run_id)
        if tenant_id is not None:
            q = q.where(t.tenant_id == tenant_id)
        with self.engine.connect() as c:
            r = c.execute(q).first()
        return _row(r) if r else None

    def get_inputs(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            return c.execute(select(db.runs.c.inputs).where(db.runs.c.id == run_id)).scalar()

    def list_runs(self, tenant_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        t = db.runs.c
        q = select(*[c for c in db.runs.c if c.name != "inputs"]).order_by(t.created.desc(), t.id.desc()).limit(limit)
        if tenant_id is not None:
            q = q.where(t.tenant_id == tenant_id)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    def update_run(self, run_id: str, **fields: Any) -> None:
        fields = {k: v for k, v in fields.items() if k in db.runs.c}
        with self.engine.begin() as c:
            c.execute(update(db.runs).where(db.runs.c.id == run_id).values(**fields, updated=time.time()))

    def append_event(self, run_id: str, ev: dict[str, Any]) -> None:
        try:
            with self.engine.begin() as c:
                c.execute(
                    insert(db.run_events).values(
                        run_id=run_id,
                        seq=ev["seq"],
                        ts=ev["ts"],
                        type=ev["type"],
                        node=ev.get("node"),
                        msg=ev.get("msg"),
                        data=json.loads(json.dumps(ev.get("data") or {}, default=str)),
                    )
                )
        except IntegrityError as e:
            raise EventConflict(f"run {run_id} seq {ev['seq']} already written") from e

    def events(self, run_id: str, after: int = -1) -> list[dict[str, Any]]:
        e = db.run_events.c
        q = select(e.seq, e.ts, e.type, e.node, e.msg, e.data).where(e.run_id == run_id, e.seq > after)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q.order_by(e.seq))]

    def record_artifact(self, run_id: str, meta: dict[str, Any]) -> None:
        row = {"run_id": run_id, "created": time.time(), **meta}
        with self.engine.begin() as c:
            a = db.artifacts.c
            c.execute(db.artifacts.delete().where(a.run_id == run_id, a.name == meta["name"]))
            c.execute(insert(db.artifacts).values(**row))

    def artifacts(self, run_id: str) -> list[dict[str, Any]]:
        a = db.artifacts.c
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(select(db.artifacts).where(a.run_id == run_id).order_by(a.name))]

    def counts_by_status(self) -> dict[str, int]:
        t = db.runs.c
        with self.engine.connect() as c:
            return {s: n for s, n in c.execute(select(t.status, func.count()).group_by(t.status))}

    def ping(self) -> None:
        cur, head = db.schema_status(self.engine)
        if cur != head:
            raise RuntimeError(f"database schema at {cur or 'nothing'}, code expects {head}: run `horizon migrate`")
