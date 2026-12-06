"""Run service: the one place a pipeline run is started, whether from the CLI or the HTTP API.

A run is a job with an id (its output folder name), a status and an event stream. Jobs execute on a
bounded worker pool, so the API answers immediately and concurrent requests queue instead of
overloading the model providers. Each run writes `status.json` and `events.jsonl` as it goes, which
means the run list and every timeline survive a server restart and finished runs replay from disk.

Scaling out is a deployment change, not a code change: the worker pool becomes a queue consumer
(e.g. Redis/RQ or a cloud task queue) and `events.jsonl` becomes a pub/sub channel.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from .config import RUNS
from .events import EventBus
from .rfp import apply_diff, save_rfp
from .state import RFP, RequirementDiff

# awaiting_approval / rejected: human release gate (compliance.approval)
Status = Literal["queued", "running", "succeeded", "failed", "awaiting_approval", "rejected"]


@dataclass
class Run:
    id: str
    dir: Path
    kind: Literal["base", "revised"]
    mode: str
    bus: EventBus
    baseline: str | None = None
    status: Status = "queued"
    created: float = field(default_factory=time.time)
    finished: float | None = None
    error: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)
    tenant: str | None = None  # residency / audit context (compliance layer)
    require_approval: bool | None = None  # None: HORIZON_REQUIRE_APPROVAL

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "mode": self.mode,
            "status": self.status,
            "baseline": self.baseline,
            "created": self.created,
            "finished": self.finished,
            "error": self.error,
            "summary": self.summary,
        }

    def save(self) -> None:
        (self.dir / "status.json").write_text(json.dumps(self.to_json(), indent=1))


def new_run_id(label: str) -> str:
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{label}"


def _headline(run_dir: Path) -> dict[str, Any]:
    """The deck's opening slide is the proposal's answer: its title is the headline, its takeaway the ask."""
    f = run_dir / "slides.json"
    if not f.exists():
        return {}
    slides = json.loads(f.read_text())
    if not slides:
        return {}
    return {"slides": len(slides), "headline": slides[0].get("title"), "ask": slides[0].get("takeaway")}


def summarize(manifest: dict[str, Any], run_dir: Path | None = None) -> dict[str, Any]:
    c = manifest.get("cost", {})
    gates = manifest.get("final_gates", {})
    return {
        "revision_note": manifest.get("revision_note"),
        "qa_rounds": manifest.get("qa_rounds"),
        "gates_passed": sum(gates.values()),
        "gates_total": len(gates),
        "open_issues": manifest.get("unresolved_issues"),
        "usd_paid": c.get("usd_paid"),
        "usd_list_price": c.get("usd_list_price"),
        "llm_calls": c.get("calls"),
        "cache_hits": c.get("cache_hits"),
        "wall_clock_s": c.get("wall_clock_s"),
        "rfp_version": manifest.get("rfp_version"),
        **(_headline(run_dir) if run_dir else {}),
    }


def execute(run: Run, rfp: RFP) -> dict[str, Any]:
    """Run the pipeline synchronously and write all artefacts. Returns the manifest."""
    from .compliance.runtime import begin_run, finish_failed_run, finish_run
    from .graph import Pipeline
    from .llm import LLM
    from .render import refresh_deck
    from .report import write_outputs

    t0 = time.time()
    run.status = "running"
    run.save()
    run.bus.emit(
        "run_start",
        None,
        f"{run.kind} run {run.id} ({run.mode})",
        kind=run.kind,
        mode=run.mode,
        baseline=run.baseline,
        rfp_version=rfp.version,
    )
    sess = llm = None
    try:
        sess = begin_run(run.id, run.dir, tenant=run.tenant, require_approval=run.require_approval)
        llm = LLM(mode=run.mode, compliance=sess)
        pipe = Pipeline(llm=llm, bus=run.bus)
        st = pipe.run(rfp)
        baseline_dir = RUNS / run.baseline if run.baseline else None
        manifest = write_outputs(st, pipe, run.dir, baseline_dir, t0)
        run.summary = summarize(manifest, run.dir)
        comp = finish_run(sess, llm, run.dir, "succeeded")
        refresh_deck(run.dir)  # adds the compliance appendix now that compliance.json exists
        run.summary["compliance"] = {k: comp["slide"][k] for k in ("residency", "human_review", "policy_refusals")}
        run.bus.emit("compliance", None, "compliance report written", **run.summary["compliance"])
        run.status = "awaiting_approval" if comp["human_review"]["status"] == "awaiting_approval" else "succeeded"
        run.bus.emit("run_end", None, "run complete", status=run.status, summary=run.summary)
        (RUNS / "LATEST").write_text(run.id)
        return manifest
    except Exception as e:
        run.status, run.error = "failed", f"{type(e).__name__}: {e}"
        finish_failed_run(sess, llm, run.dir)
        run.bus.emit(
            "run_end",
            None,
            f"run failed: {run.error}",
            status="failed",
            error=run.error,
            traceback=traceback.format_exc(limit=6),
        )
        raise
    finally:
        run.finished = time.time()
        run.save()
        run.bus.close()


class RunService:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="run")
        self._active: dict[str, Run] = {}
        self._lock = threading.Lock()
        RUNS.mkdir(exist_ok=True)

    # ------------------------------------------------------------------ start
    def submit(
        self,
        rfp: RFP,
        kind: Literal["base", "revised"] = "base",
        mode: str = "live",
        baseline: str | None = None,
        *,
        tenant: str | None = None,
        require_approval: bool | None = None,
    ) -> Run:
        rid = new_run_id(kind)
        d = RUNS / rid
        d.mkdir(parents=True)
        run = Run(
            id=rid,
            dir=d,
            kind=kind,
            mode=mode,
            baseline=baseline,
            bus=EventBus(sink=d / "events.jsonl", echo=False),
            tenant=tenant,
            require_approval=require_approval,
        )
        run.save()
        with self._lock:
            self._active[rid] = run
        self._pool.submit(self._guarded, run, rfp)
        return run

    def submit_revision(
        self, diff: RequirementDiff, base_rfp: RFP, mode: str = "live", baseline: str | None = None
    ) -> Run:
        new = apply_diff(base_rfp, diff, version=f"{base_rfp.version}+rev")
        run = self.submit(new, "revised", mode, baseline)
        save_rfp(new, run.dir / "rfp_input.yaml")
        (run.dir / "requirement_diff.json").write_text(diff.model_dump_json(indent=1))
        return run

    @staticmethod
    def _guarded(run: Run, rfp: RFP) -> None:
        with contextlib.suppress(Exception):  # the failure is recorded on the run and in its event stream
            execute(run, rfp)

    # ------------------------------------------------------------------ query
    def get(self, rid: str) -> dict[str, Any] | None:
        with self._lock:
            if rid in self._active:
                return self._active[rid].to_json()
        f = RUNS / rid / "status.json"
        if f.exists():
            status = json.loads(f.read_text())
            summary = status.setdefault("summary", {}) or {}
            if status.get("status") == "succeeded" and not summary.get("headline"):
                summary.update(_headline(RUNS / rid))  # runs saved before headlines were recorded
                man = RUNS / rid / "manifest.json"
                if man.exists():
                    summary.setdefault("revision_note", json.loads(man.read_text()).get("revision_note"))
                status["summary"] = summary
            return status
        m = RUNS / rid / "manifest.json"
        if m.exists():  # runs made before status.json existed (CLI history)
            man = json.loads(m.read_text())
            return {
                "id": rid,
                "kind": "revised" if "revised" in rid else "base",
                "mode": "live",
                "status": "succeeded",
                "baseline": None,
                "created": (RUNS / rid).stat().st_mtime,
                "finished": (RUNS / rid).stat().st_mtime,
                "error": None,
                "summary": summarize(man, RUNS / rid),
            }
        return None

    def set_status(self, rid: str, status: Status) -> None:
        """Update an in-memory run's status (human approval decisions; status.json is written by the caller)."""
        with self._lock:
            run = self._active.get(rid)
            if run is not None:
                run.status = status

    def bus(self, rid: str) -> EventBus | None:
        with self._lock:
            run = self._active.get(rid)
        return run.bus if run else None

    def list(self) -> list[dict[str, Any]]:
        out = [r for d in sorted(RUNS.iterdir(), reverse=True) if d.is_dir() and (r := self.get(d.name))]
        return out
