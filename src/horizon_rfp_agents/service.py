"""Run service: the one place a pipeline run is started, whether from the CLI or the HTTP API.

A run is a job with an id (its output folder name), a status and an event stream. Jobs execute on a
bounded worker pool, so the API answers immediately and concurrent requests queue instead of
overloading the model providers. Each run writes `status.json` and `events.jsonl` as it goes, which
means the run list and every timeline survive a server restart and finished runs replay from disk.

`RunService` is the HTTP-facing facade over `horizon_rfp_agents.runtime`, which provides durable storage
(filesystem or Postgres), a job queue with separate worker processes, resumable runs and cross-replica
event streaming. See docs/runtime.md.
"""

from __future__ import annotations

import json
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from .config import RUNS
from .events import EventBus
from .rfp import apply_diff
from .state import RFP, RequirementDiff

# awaiting_approval / rejected: human release gate (compliance.approval)
Status = Literal["queued", "running", "succeeded", "failed", "cancelled", "awaiting_approval", "rejected"]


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


def _client(run_dir: Path) -> dict[str, Any]:
    """The client the proposal is for (from the run's own brief), so lists can tell proposals apart."""
    f = run_dir / "rfp.json"
    try:
        name = json.loads(f.read_text()).get("client") if f.exists() else None
    except (json.JSONDecodeError, OSError):
        name = None
    return {"client": name} if name else {}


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
        **(_client(run_dir) if run_dir else {}),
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
        baseline_dir = RUNS / run.baseline if run.baseline else None
        pipe = Pipeline(llm=llm, bus=run.bus, baseline_dir=baseline_dir)  # revisions reuse locks
        st = pipe.run(rfp)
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
    """The API's view of runs, backed by the production runtime (`horizon_rfp_agents.runtime`).

    Which backends serve it (filesystem or Postgres, in-process or worker queue, local or S3 artefacts)
    is decided by environment variables; see docs/runtime.md. `execute()` above remains the synchronous
    path used by the CLI.
    """

    def __init__(self, workers: int | None = None, runtime: Any = None):
        self._runtime = runtime

    @property
    def rt(self):
        if self._runtime is not None:
            return self._runtime
        from .runtime import get_runtime

        return get_runtime()

    # ------------------------------------------------------------------ start
    def submit(
        self,
        rfp: RFP,
        kind: Literal["base", "revised"] = "base",
        mode: str = "live",
        baseline: str | None = None,
        tenant_id: str = "default",
        files: dict[str, bytes] | None = None,
        require_approval: bool | None = None,
    ) -> dict[str, Any]:
        return self.rt.submit(rfp, kind, mode, baseline, tenant_id, files, require_approval=require_approval)

    def submit_revision(
        self,
        diff: RequirementDiff,
        base_rfp: RFP,
        mode: str = "live",
        baseline: str | None = None,
        tenant_id: str = "default",
    ) -> dict[str, Any]:
        import yaml

        new = apply_diff(base_rfp, diff, version=f"{base_rfp.version}+rev")
        files = {
            "rfp_input.yaml": yaml.safe_dump(new.model_dump(), sort_keys=False, allow_unicode=True).encode(),
            "requirement_diff.json": diff.model_dump_json(indent=1).encode(),
        }
        return self.submit(new, "revised", mode, baseline, tenant_id, files)

    # ------------------------------------------------------------------ query
    def get(self, rid: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        return self.rt.get(rid, tenant_id)

    def list(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        return self.rt.list(tenant_id)

    def set_status(self, rid: str, status: Status) -> None:
        """Record a human approval decision on the run record (the files are updated by compliance.approval)."""
        self.rt.store.update_run(rid, status=status)

    def cancel(self, rid: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        return self.rt.cancel(rid, tenant_id)
