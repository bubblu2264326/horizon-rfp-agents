"""HTTP API for the web console.

    GET  /api/health
    GET  /api/config                    models, profile, budget, gate catalogue
    GET  /api/graph                     orchestration graph (nodes + edges) for the UI
    GET  /api/rfp                       the shipped RFP
    GET  /api/runs                      run history (newest first)
    POST /api/runs                      start a base run                      -> 202 {run}
    POST /api/revisions/preview         client wording -> proposed RequirementDiff (nothing applied)
    POST /api/revisions                 apply a confirmed diff and start a revised run -> 202 {run}
    GET  /api/runs/{id}                 status + summary
    GET  /api/runs/{id}/events          Server-Sent Events; resumable with Last-Event-ID
    GET  /api/runs/{id}/files/{name}    run artefacts (deck.pptx, trace.html, *.json)
    GET  /api/kb/search|graph|methods   knowledge layer (see knowledge/api.py)
    GET  /api/runs/{id}/compliance      AI register + compliance report (compliance.json)
    GET  /api/runs/{id}/audit/verify    verify the run's hash-chained audit log
    POST /api/runs/{id}/approve         human release gate: approve  {reviewer, note}
    POST /api/runs/{id}/reject          human release gate: reject   {reviewer, note}

Run with:  uv run horizon serve   (or: uvicorn horizon_rfp_agents.api:app)
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .compliance.approval import GATED_ARTEFACTS, ApprovalError, decide, is_released
from .compliance.audit import verify_run
from .config import RUNS, SETTINGS
from .knowledge.api import router as kb_router
from .rfp import load_rfp
from .service import RunService
from .state import RequirementDiff

ARTEFACTS = {
    "deck.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "deck.pdf": "application/pdf",
    "trace.html": "text/html",
    **{
        f"{n}.json": "application/json"
        for n in (
            "slides",
            "gates",
            "cost",
            "research",
            "claims",
            "business_case",
            "facts",
            "critiques",
            "rfp",
            "manifest",
            "change_report",
            "requirement_diff",
            "status",
            "compliance",
            "approval",
        )
    },
    "compliance.md": "text/markdown",
    "audit.jsonl": "application/x-ndjson",
}

app = FastAPI(title="Horizon RFP agents", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)
service = RunService(workers=2)
app.include_router(kb_router)


class StartRun(BaseModel):
    mode: Literal["live", "replay", "refresh"] = "live"
    tenant: str | None = None  # residency / audit context; see docs/compliance.md
    require_approval: bool | None = None  # None: HORIZON_REQUIRE_APPROVAL


class ReviewDecision(BaseModel):
    reviewer: str
    note: str = ""


class PreviewRevision(BaseModel):
    text: str
    baseline: str | None = None


class ApplyRevision(BaseModel):
    diff: RequirementDiff
    baseline: str | None = None
    mode: Literal["live", "replay"] = "live"


def _run_dir(rid: str) -> Path:
    d = (RUNS / rid).resolve()
    if d.parent != RUNS.resolve() or not d.is_dir():
        raise HTTPException(404, f"run {rid} not found")
    return d


def _latest_ok() -> str | None:
    for r in service.list():
        if r["status"] == "succeeded" and r["kind"] == "base":
            return r["id"]
    return None


# ---------------------------------------------------------------------- metadata
@app.get("/")
def root() -> dict[str, Any]:
    return {"service": "horizon-rfp-agents", "docs": "/docs", "runs": "/api/runs"}


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "llm_mode": SETTINGS.llm_mode, "profile": SETTINGS.profile.name}


@app.get("/api/config")
def config() -> dict[str, Any]:
    p = SETTINGS.profile
    role = lambda s: {"provider": s.provider, "model": s.model, "effort": s.effort}
    return {
        "profile": SETTINGS.profile.name,
        "notes": SETTINGS.profile.notes,
        "llm_mode": SETTINGS.llm_mode,
        "budget_usd": SETTINGS.run_budget_usd,
        "max_critique_rounds": SETTINGS.max_critique_rounds,
        "models": {
            "research": role(p.research),
            "strategy": role(p.strategy),
            "judge": role(p.judge),
            "verifier": role(p.verifier),
        },
    }


@app.get("/api/graph")
def graph() -> dict[str, Any]:
    from .graph import BRANCHES, EDGES, NODE_AGENT, NODES

    edges = [{"source": a, "target": b, "conditional": False} for a, b in EDGES]
    edges += [{"source": src, "target": t, "conditional": True} for src, (_, ts) in BRANCHES.items() for t in ts]
    return {"nodes": [{"id": n, "agent": NODE_AGENT[n]} for n in NODES], "edges": edges}


@app.get("/api/rfp")
def rfp() -> dict[str, Any]:
    return load_rfp().model_dump()


# ---------------------------------------------------------------------- runs
@app.get("/api/runs")
def list_runs() -> list[dict[str, Any]]:
    return service.list()


@app.post("/api/runs", status_code=202)
def start_run(body: StartRun) -> dict[str, Any]:
    return service.submit(
        load_rfp(), "base", body.mode, tenant=body.tenant, require_approval=body.require_approval
    ).to_json()


@app.get("/api/runs/{rid}")
def get_run(rid: str) -> dict[str, Any]:
    r = service.get(rid)
    if not r:
        raise HTTPException(404, f"run {rid} not found")
    return r


@app.post("/api/revisions/preview")
def preview_revision(body: PreviewRevision) -> dict[str, Any]:
    from .revision import baseline_rfp, propose_diff

    base = body.baseline or _latest_ok()
    diff = propose_diff(baseline_rfp(RUNS / base if base else None), body.text)
    return {"baseline": base, "diff": diff.model_dump()}


@app.post("/api/revisions", status_code=202)
def apply_revision(body: ApplyRevision) -> dict[str, Any]:
    from .revision import baseline_rfp

    base = body.baseline or _latest_ok()
    run = service.submit_revision(body.diff, baseline_rfp(RUNS / base if base else None), body.mode, base)
    return run.to_json()


@app.get("/api/runs/{rid}/files/{name}")
def run_file(rid: str, name: str) -> FileResponse:
    if name not in ARTEFACTS:
        raise HTTPException(404, f"unknown artefact {name}")
    f = _run_dir(rid) / name
    if name in GATED_ARTEFACTS and not is_released(f.parent):
        raise HTTPException(409, f"{name} is withheld until a reviewer approves run {rid}")
    if not f.exists():
        raise HTTPException(404, f"{name} not produced by run {rid}")
    return FileResponse(f, media_type=ARTEFACTS[name], filename=name if name.endswith((".pptx", ".pdf")) else None)


# ---------------------------------------------------------------------- compliance
@app.get("/api/runs/{rid}/compliance")
def run_compliance(rid: str) -> dict[str, Any]:
    f = _run_dir(rid) / "compliance.json"
    if not f.exists():
        raise HTTPException(404, f"no compliance report for run {rid}")
    return json.loads(f.read_text())


@app.get("/api/runs/{rid}/audit/verify")
def run_audit_verify(rid: str) -> dict[str, Any]:
    return verify_run(_run_dir(rid)).to_json()


def _review(rid: str, decision: Literal["approve", "reject"], body: ReviewDecision) -> dict[str, Any]:
    try:
        st = decide(_run_dir(rid), decision, body.reviewer, body.note)
    except ApprovalError as e:
        raise HTTPException(e.code, str(e)) from e
    service.set_status(rid, "succeeded" if decision == "approve" else "rejected")
    return {"run": service.get(rid), "approval": st}


@app.post("/api/runs/{rid}/approve")
def approve_run(rid: str, body: ReviewDecision) -> dict[str, Any]:
    return _review(rid, "approve", body)


@app.post("/api/runs/{rid}/reject")
def reject_run(rid: str, body: ReviewDecision) -> dict[str, Any]:
    return _review(rid, "reject", body)


# ---------------------------------------------------------------------- live events
def _sse(ev: dict[str, Any]) -> str:
    return f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n"


def _from_disk(d: Path, after: int) -> Iterator[dict[str, Any]]:
    f = d / "events.jsonl"
    if f.exists():
        for line in f.read_text().splitlines():
            ev = json.loads(line)
            if ev["seq"] > after:
                yield ev


@app.get("/api/runs/{rid}/events")
async def run_events(rid: str, last_event_id: str | None = Header(None)) -> StreamingResponse:
    d = _run_dir(rid)
    after = int(last_event_id) if last_event_id and last_event_id.isdigit() else -1

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        bus = service.bus(rid)
        if bus is None:  # finished (or historical) run: replay the log, then tell the client we're done
            for ev in _from_disk(d, after):
                yield _sse(ev)
            yield "event: eof\ndata: {}\n\n"
            return
        it = bus.follow(after, heartbeat_s=10)
        while True:
            ev = await asyncio.to_thread(next, it, StopIteration)
            if ev is StopIteration:
                break
            yield ": keep-alive\n\n" if ev is None else _sse(ev)
        yield "event: eof\ndata: {}\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
