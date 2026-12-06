"""Execute one run attempt: idempotent, resumable, cancellable.

* Idempotent  - a run already in a terminal state is acknowledged without running again, so a duplicate
                delivery from the at-least-once queue is harmless.
* Resumable   - the LangGraph graph is compiled with a checkpointer (Postgres in production, SQLite in dev)
                keyed by thread_id = run_id, with `durability="sync"` so each completed node is on disk
                before the next starts. A re-delivered run continues after its last completed node
                (`invoke(None, config)`); the LLM record/replay cache makes any re-executed call free.
                The event log continues its sequence numbers and the cost ledger is rebuilt from earlier
                `llm_call` events, so the timeline and the cost report cover all attempts.
* Cancellable - cancellation (or losing the job lease) is checked at every node boundary.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError

from . import metrics
from .eventstream import PersistentEventBus
from .logs import log_context
from .store import TERMINAL, EventConflict
from .tracing import RunTracer

if TYPE_CHECKING:
    from .core import Runtime
    from .queue import Job

log = logging.getLogger("horizon.executor")

Outcome = Literal["succeeded", "failed", "cancelled", "retry", "skipped", "lost"]
RECURSION_LIMIT = 40  # same as Pipeline.run


class RunCancelled(Exception):
    pass


class LeaseLost(Exception):
    pass


def _non_retryable() -> tuple[type[BaseException], ...]:
    from ..llm import BudgetExceeded, ReplayMiss

    return (ReplayMiss, BudgetExceeded, ValidationError, RunCancelled, KeyError, ValueError)


def restore_ledger(ledger: Any, events: list[dict[str, Any]]) -> int:
    """Re-add model calls recorded by earlier attempts so cost.json/manifest cover the whole run."""
    from ..llm import CallRecord

    n = 0
    for ev in events:
        if ev.get("type") != "llm_call":
            continue
        d = ev.get("data") or {}
        ledger.calls.append(
            CallRecord(
                agent=str(ev.get("node")),
                purpose=str(d.get("purpose")),
                provider=str(d.get("provider")),
                model=str(d.get("model")),
                input_tokens=int(d.get("input_tokens") or 0),
                output_tokens=int(d.get("output_tokens") or 0),
                cached_tokens=0,
                usd=float(d.get("usd") or 0.0),
                list_usd=float(d.get("list_usd") or 0.0),
                latency_s=float(d.get("latency_s") or 0.0),
                cache_hit=bool(d.get("cache_hit")),
                repairs=int(d.get("repairs") or 0),
                fallback_used=bool(d.get("fallback")),
                ok=bool(d.get("ok", True)),
                key="",
                saved_usd=float(d.get("saved_usd") or 0.0),
            )
        )
        n += 1
    return n


def _last_completed_node(events: list[dict[str, Any]]) -> str | None:
    for ev in reversed(events):
        if ev.get("type") == "node_end":
            return ev.get("node")
    return None


def run_graph(pipe: Any, rfp: Any, run_id: str, checkpointer: Any) -> tuple[dict[str, Any], str]:
    """Run (or resume) the pipeline graph. Returns (final state, how it started)."""
    app = pipe.build(checkpointer=checkpointer)
    if checkpointer is None:
        return app.invoke({"rfp": rfp}, {"recursion_limit": RECURSION_LIMIT}), "fresh"
    cfg = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": run_id}}
    snap = app.get_state(cfg)
    if snap.values and not snap.next:
        return dict(snap.values), "completed"  # graph had finished; only the outputs were lost
    if snap.next:
        return app.invoke(None, cfg, durability="sync"), "resumed"
    return app.invoke({"rfp": rfp}, cfg, durability="sync"), "fresh"


def execute_run(rt: Runtime, job: Job, cancel: threading.Event, lost: threading.Event | None = None) -> Outcome:
    run_id = job.run_id
    rec = rt.store.get_run(run_id)
    if rec is None:
        log.error("job for unknown run %s", run_id)
        return "failed"
    if rec["status"] in TERMINAL:
        log.info("run %s already %s; acknowledging duplicate delivery", run_id, rec["status"])
        return "skipped"
    tenant = rec.get("tenant_id") or "default"
    with log_context(run_id=run_id, tenant_id=tenant):
        return _execute(rt, job, rec, cancel, lost or threading.Event())


def _execute(rt: Runtime, job: Job, rec: dict[str, Any], cancel: threading.Event, lost: threading.Event) -> Outcome:
    from ..compliance.runtime import begin_run, finish_failed_run, finish_run
    from ..graph import Pipeline
    from ..llm import LLM
    from ..render import refresh_deck
    from ..report import write_outputs
    from ..service import summarize
    from ..state import RFP

    run_id, tenant = rec["id"], rec.get("tenant_id") or "default"

    def guard(type: str, node: str | None) -> None:
        if type == "node_start":
            if lost.is_set():
                raise LeaseLost(run_id)
            if cancel.is_set():
                raise RunCancelled(run_id)

    tracer = RunTracer(run_id, tenant, job.attempts)
    bus = PersistentEventBus(
        run_id, rt.store, rt.fanout, listeners=[metrics.observe_event, tracer], before_emit=[guard]
    )
    prior = list(bus.events)
    started = rec.get("started") or time.time()
    rt.store.update_run(run_id, status="running", started=started, attempt=job.attempts, error=None)
    tracer.start()
    if not any(e["type"] == "run_start" for e in prior):
        log.info("run started (attempt %s)", job.attempts)
        bus.emit(
            "run_start",
            None,
            f"{rec['kind']} run {run_id} ({rec['mode']})",
            kind=rec["kind"],
            mode=rec["mode"],
            baseline=rec.get("baseline"),
            tenant_id=tenant,
            attempt=job.attempts,
        )
    else:
        after = _last_completed_node(prior)
        log.info("run resuming (attempt %s) after node %s", job.attempts, after)
        bus.emit(
            "run_resumed",
            None,
            f"attempt {job.attempts}: resuming after {after or 'start'}",
            attempt=job.attempts,
            after_node=after,
        )

    tmp: Path | None = None
    sess = workdir = None
    pipe = None
    try:
        inputs = rt.store.get_inputs(run_id) or {}
        rfp = RFP.model_validate(inputs["rfp"])
        workdir, tmp = rt.workdir(run_id)
        baseline_dir = rt.materialize_baseline(rec.get("baseline"), tmp or workdir.parent)
        # compliance: residency policy, redaction and the hash-chained audit log (compliance.runtime)
        sess = begin_run(run_id, workdir, tenant=tenant, require_approval=inputs.get("require_approval"))
        pipe = Pipeline(
            llm=LLM(mode=rec["mode"], compliance=sess), bus=bus, baseline_dir=baseline_dir
        )  # revisions reuse locks
        restore_ledger(pipe.llm.ledger, prior)
        with rt.checkpointer() as cp:
            st, how = run_graph(pipe, rfp, run_id, cp)
            log.info("graph finished (%s)", how)
            if lost.is_set():  # a zombie must not publish outputs over the new owner's
                raise LeaseLost(run_id)
            manifest = write_outputs(st, pipe, workdir, baseline_dir, started)
            summary = summarize(manifest, workdir)
            comp = finish_run(sess, pipe.llm, workdir, "succeeded")
            refresh_deck(workdir)  # adds the compliance appendix now that compliance.json exists
            summary["compliance"] = {k: comp["slide"][k] for k in ("residency", "human_review", "policy_refusals")}
            status = "awaiting_approval" if comp["human_review"]["status"] == "awaiting_approval" else "succeeded"
            rt.publish_artifacts(run_id, workdir)
            if cp is not None:
                try:
                    cp.delete_thread(run_id)  # outputs are durable now; the checkpoints have done their job
                except Exception:
                    log.warning("could not delete checkpoints for %s", run_id, exc_info=True)
        finished = time.time()
        bus.emit("compliance", None, "compliance report written", **summary["compliance"])
        rt.store.update_run(run_id, status=status, summary=summary, finished=finished, error=None)
        rt.mark_latest(run_id)
        bus.emit("run_end", None, "run complete", status=status, summary=summary)
        metrics.observe_run_end(status, finished - started)
        tracer.end(status)
        log.info("run %s", status)
        return "succeeded"
    except RunCancelled:
        _close_compliance(finish_failed_run, sess, pipe, workdir)
        finished = time.time()
        rt.store.update_run(run_id, status="cancelled", finished=finished, error="cancelled")
        bus.emit("run_end", None, "run cancelled", status="cancelled")
        metrics.observe_run_end("cancelled", finished - started)
        tracer.end("cancelled")
        log.info("run cancelled")
        return "cancelled"
    except (LeaseLost, EventConflict) as e:
        tracer.end("lost", str(e))
        log.warning("lost ownership of run (%s); stopping without touching its state", type(e).__name__)
        return "lost"
    except Exception as e:
        if lost.is_set():  # whatever went wrong, the run belongs to another worker now
            tracer.end("lost", str(e))
            log.warning("attempt ended after losing the lease (%s); leaving the run to its new owner", e)
            return "lost"
        err = f"{type(e).__name__}: {e}"
        tb = traceback.format_exc(limit=6)
        retry = not isinstance(e, _non_retryable()) and job.attempts < job.max_attempts
        if retry:
            rt.store.update_run(run_id, status="queued", error=err)
            bus.emit(
                "run_retry", None, f"attempt {job.attempts} failed, will retry: {err}", error=err, attempt=job.attempts
            )
            tracer.end("retry", err)
            log.warning("attempt %s failed, retrying: %s", job.attempts, err)
            return "retry"
        _close_compliance(finish_failed_run, sess, pipe, workdir)
        if workdir is not None and tmp is not None:
            with contextlib.suppress(Exception):
                rt.publish_artifacts(run_id, workdir)
        finished = time.time()
        rt.store.update_run(run_id, status="failed", error=err, finished=finished)
        bus.emit("run_end", None, f"run failed: {err}", status="failed", error=err, traceback=tb)
        metrics.observe_run_end("failed", finished - started)
        tracer.end("failed", err)
        log.error("run failed: %s", err)
        return "failed"
    finally:
        bus.close()
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _close_compliance(fn: Any, sess: Any, pipe: Any, workdir: Path | None) -> None:
    """Write the failed/cancelled run's compliance record; never mask the original outcome."""
    if sess is None or workdir is None:
        return
    try:
        fn(sess, pipe.llm if pipe is not None else None, workdir)
    except Exception:
        log.warning("could not write the compliance record", exc_info=True)


def scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="horizon-run-"))
