"""HTTP API for the web console.

    GET  /api/health
    GET  /api/config                    models, profile, budget, gate catalogue
    GET  /api/graph                     orchestration graph (nodes + edges) for the UI
    GET  /api/rfp                       the shipped RFP
    POST /api/intake                    client brief (text or .txt/.md/.pdf/.docx) -> {draft, rfp|null, check}
    POST /api/intake/check              edited draft -> {rfp|null, check} (deterministic, no model call)
    GET  /api/runs                      run history (newest first)
    POST /api/runs                      start a base run (shipped RFP, or `rfp` from intake) -> 202 {run}
    POST /api/revisions/preview         client wording -> proposed RequirementDiff (nothing applied)
    POST /api/revisions                 apply a confirmed diff and start a revised run -> 202 {run}
    GET  /api/runs/{id}                 status + summary
    POST /api/runs/{id}/cancel          cancel a queued or running run          -> 202 {run}
    GET  /api/runs/{id}/events          Server-Sent Events; resumable with Last-Event-ID
    GET  /api/runs/{id}/files/{name}    run artefacts (deck.pptx, deck.html, trace.html, *.json)
    GET  /api/kb/search|graph|methods   knowledge layer (see knowledge/api.py)
    GET  /api/runs/{id}/compliance      AI register + compliance report (compliance.json)
    GET  /api/runs/{id}/audit/verify    verify the run's hash-chained audit log
    POST /api/runs/{id}/approve         human release gate: approve  {reviewer, note}
    POST /api/runs/{id}/reject          human release gate: reject   {reviewer, note}
    GET  /healthz  /readyz  /metrics    liveness, readiness (DB/queue/object store/events), Prometheus

Runs belong to a tenant: with HORIZON_API_KEYS set, every /api/* call needs `X-API-Key` and only sees its
tenant's runs. Backends (filesystem/Postgres, inline/worker queue, local/S3, Redis fan-out) come from the
environment; see docs/runtime.md.

Run with:  uv run horizon api   (or: horizon serve, uvicorn horizon_rfp_agents.api:app)
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import tempfile
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from .compliance.approval import GATED_ARTEFACTS, ApprovalError, decide, is_released
from .compliance.audit import verify_run
from .config import RUNS, SETTINGS  # noqa: F401  (RUNS kept for callers/tests that patch it)
from .gates import GATE_CATALOGUE
from .intake import BriefDraft, build_rfp, extract_text, intake
from .knowledge.api import router as kb_router
from .llm import LLMError
from .rfp import load_rfp
from .runtime import DEFAULT_TENANT, RuntimeSettings
from .runtime.auth import ApiKeyMiddleware, parse_keys
from .runtime.store import LimitExceeded
from .service import RunService
from .state import RFP, RequirementDiff

ARTEFACTS = {
    "deck.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "deck.pdf": "application/pdf",
    "trace.html": "text/html",
    "deck.html": "text/html",
    "story.html": "text/html",
    "deck_qa.json": "application/json",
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
            "quality",
            "locks",
        )
    },
    "compliance.md": "text/markdown",
    "audit.jsonl": "application/x-ndjson",
}


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    from .runtime.logs import setup_logging
    from .runtime.tracing import setup_tracing

    rs = RuntimeSettings.from_env()
    setup_logging(rs.log_format, rs.log_level)
    setup_tracing("horizon-api", rs.otel_endpoint)
    service.rt.recover_inline()
    yield


app = FastAPI(title="Mandate API (Horizon RFP agents)", version="1.1.0", lifespan=lifespan)
API_KEYS = parse_keys(RuntimeSettings.from_env().api_keys)  # {sha256: tenant}; empty = auth off
app.add_middleware(ApiKeyMiddleware, keys=lambda: API_KEYS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)
service = RunService()
app.include_router(kb_router)


def tenant(request: Request) -> str:
    return getattr(request.state, "tenant_id", None) or DEFAULT_TENANT


class StartRun(BaseModel):
    mode: Literal["live", "replay", "refresh"] = "live"
    tenant: str | None = None  # residency / audit context; see docs/compliance.md
    require_approval: bool | None = None  # None: HORIZON_REQUIRE_APPROVAL
    rfp: RFP | None = None  # a client brief from /api/intake; None = the shipped RFP (unchanged default path)


class IntakeRequest(BaseModel):
    text: str | None = None
    file_name: str | None = None
    file_b64: str | None = None  # the uploaded file's bytes, base64 (keeps the API JSON-only)


class IntakeCheckRequest(BaseModel):
    draft: BriefDraft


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


def _run(rid: str, tid: str) -> dict[str, Any]:
    r = service.get(rid, tid)
    if not r:
        raise HTTPException(404, f"run {rid} not found")
    return r


def _latest_ok(tid: str) -> str | None:
    for r in service.list(tid):
        if r["status"] == "succeeded" and r["kind"] == "base":
            return r["id"]
    return None


def _baseline_rfp(base: str | None, tid: str):
    """The RFP a revision applies to: the baseline run's rfp.json (from any object store), else the shipped RFP."""
    from .revision import baseline_rfp

    if not base:
        return baseline_rfp(None)
    _run(base, tid)
    with tempfile.TemporaryDirectory() as scratch:
        return baseline_rfp(service.rt.materialize_baseline(base, Path(scratch)))


def _admit(fn, *a: Any, **kw: Any) -> dict[str, Any]:
    try:
        return fn(*a, **kw)
    except LimitExceeded as e:
        raise HTTPException(429, {"reason": e.reason, "detail": e.detail}) from e


# ---------------------------------------------------------------------- operations
@app.get("/healthz")
def healthz() -> dict[str, Any]:
    """Liveness: the process is up and serving. Never touches dependencies."""
    return {"ok": True}


@app.get("/readyz")
def readyz() -> JSONResponse:
    """Readiness: database (schema at head), queue, object store and event fan-out all reachable."""
    r = service.rt.readiness()
    return JSONResponse(r, status_code=200 if r["ok"] else 503)


@app.get("/metrics")
def prometheus_metrics() -> Response:
    from prometheus_client import CONTENT_TYPE_LATEST

    from .runtime import metrics

    service.rt  # noqa: B018  (binds the scrape-time collectors)
    return Response(metrics.render(), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------------- metadata
@app.get("/")
def root() -> dict[str, Any]:
    return {"service": "horizon-rfp-agents", "docs": "/docs", "runs": "/api/runs"}


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "llm_mode": SETTINGS.llm_mode,
        "profile": SETTINGS.profile.name,
        "backends": service.rt.backends(),
    }


def _default_residency() -> dict[str, Any] | None:
    """Read-only: the residency a run gets when it names no tenant (HORIZON_TENANT / HORIZON_RESIDENCY)."""
    from .gateway.policy import Policy, resolve_context

    try:
        pol = Policy.load()
        ctx = resolve_context(pol)
        res = pol.residency(ctx.residency)
    except Exception:  # a broken policy file must not take the console's config down with it
        return None
    return {
        "profile": ctx.residency,
        "description": " ".join(res.description.split()),
        "home_region": ctx.home_region,
        "allowed_regions": list(res.allowed_regions),
    }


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
        "gates": GATE_CATALOGUE,
        "judge_panel": [role(s) for s in p.panel],
        "support_verifiers": [role(s) for s in p.verifiers],
        "residency": _default_residency(),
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


MAX_UPLOAD = 10 * 1024 * 1024


@app.post("/api/intake")
def intake_brief(body: IntakeRequest) -> dict[str, Any]:
    """Read a client brief into a draft RFP. Gaps are listed in `check`, never filled in."""
    text = body.text or ""
    if body.file_b64:
        try:
            data = base64.b64decode(body.file_b64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise HTTPException(400, "file_b64 is not valid base64") from e
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 10 MB")
        try:
            text = (text + "\n\n" + extract_text(body.file_name or "", data)).strip()
        except ValueError as e:
            raise HTTPException(415, str(e)) from e
        except Exception as e:  # a corrupt PDF / DOCX
            raise HTTPException(422, f"could not read {body.file_name}: {type(e).__name__}") from e
    if not text.strip():
        raise HTTPException(400, "paste the brief or upload a file")
    try:
        return intake(text)
    except LLMError as e:
        raise HTTPException(502, f"the model could not read the brief: {e}") from e


@app.post("/api/intake/check")
def intake_check(body: IntakeCheckRequest) -> dict[str, Any]:
    rfp_, check = build_rfp(body.draft)
    return {"rfp": rfp_.model_dump() if rfp_ else None, "check": check.model_dump()}


# ---------------------------------------------------------------------- runs
@app.get("/api/runs")
def list_runs(request: Request) -> list[dict[str, Any]]:
    return service.list(tenant(request))


@app.post("/api/runs", status_code=202)
def start_run(body: StartRun, request: Request) -> dict[str, Any]:
    tid = tenant(request)
    if not API_KEYS and body.tenant:  # without API keys the caller may name its tenant; with keys, the key decides
        tid = body.tenant
    if body.rfp is None:  # the shipped brief: exactly the path recorded replays were made on
        return _admit(
            service.submit, load_rfp(), "base", body.mode, tenant_id=tid, require_approval=body.require_approval
        )
    files = {"rfp.json": body.rfp.model_dump_json(indent=1).encode()}  # the run's brief, readable before it ends
    return _admit(
        service.submit, body.rfp, "base", body.mode, tenant_id=tid, files=files, require_approval=body.require_approval
    )


@app.get("/api/runs/{rid}")
def get_run(rid: str, request: Request) -> dict[str, Any]:
    return _run(rid, tenant(request))


@app.post("/api/runs/{rid}/cancel", status_code=202)
def cancel_run(rid: str, request: Request) -> dict[str, Any]:
    r = service.cancel(rid, tenant(request))
    if not r:
        raise HTTPException(404, f"run {rid} not found")
    return r


@app.post("/api/revisions/preview")
def preview_revision(body: PreviewRevision, request: Request) -> dict[str, Any]:
    from .revision import propose_diff

    tid = tenant(request)
    base = body.baseline or _latest_ok(tid)
    diff = propose_diff(_baseline_rfp(base, tid), body.text)
    return {"baseline": base, "diff": diff.model_dump()}


@app.post("/api/revisions", status_code=202)
def apply_revision(body: ApplyRevision, request: Request) -> dict[str, Any]:
    tid = tenant(request)
    base = body.baseline or _latest_ok(tid)
    return _admit(service.submit_revision, body.diff, _baseline_rfp(base, tid), body.mode, base, tid)


@app.get("/api/runs/{rid}/files/{name}", response_model=None)
def run_file(rid: str, name: str, request: Request) -> Response:
    if name not in ARTEFACTS:
        raise HTTPException(404, f"unknown artefact {name}")
    _run(rid, tenant(request))
    rt = service.rt
    if name in GATED_ARTEFACTS:
        with rt.run_files(rid, ["approval.json"], write_back=False) as d:
            if not is_released(d):
                raise HTTPException(409, f"{name} is withheld until a reviewer approves run {rid}")
    download = name if name.endswith((".pptx", ".pdf")) else None
    path = rt.artifact_path(rid, name)
    if path is not None:
        return FileResponse(path, media_type=ARTEFACTS[name], filename=download)
    if not rt.artifact_exists(rid, name):
        raise HTTPException(404, f"{name} not produced by run {rid}")
    headers = {"Content-Disposition": f'attachment; filename="{download}"'} if download else {}
    return StreamingResponse(rt.artifact_stream(rid, name), media_type=ARTEFACTS[name], headers=headers)


# ---------------------------------------------------------------------- compliance
@app.get("/api/runs/{rid}/compliance")
def run_compliance(rid: str, request: Request) -> dict[str, Any]:
    _run(rid, tenant(request))
    with service.rt.run_files(rid, ["compliance.json"], write_back=False) as d:
        f = d / "compliance.json"
        if not f.exists():
            raise HTTPException(404, f"no compliance report for run {rid}")
        return json.loads(f.read_text())


@app.get("/api/runs/{rid}/audit/verify")
def run_audit_verify(rid: str, request: Request) -> dict[str, Any]:
    _run(rid, tenant(request))
    with service.rt.run_files(rid, ["audit.jsonl", "compliance.json"], write_back=False) as d:
        return verify_run(d).to_json()


_REVIEW_FILES = ["approval.json", "audit.jsonl", "compliance.json", "compliance.md", "status.json"]


def _review(rid: str, decision: Literal["approve", "reject"], body: ReviewDecision, request: Request) -> dict[str, Any]:
    tid = tenant(request)
    _run(rid, tid)
    try:
        with service.rt.run_files(rid, _REVIEW_FILES) as d:
            st = decide(d, decision, body.reviewer, body.note)
    except ApprovalError as e:
        raise HTTPException(e.code, str(e)) from e
    service.set_status(rid, "succeeded" if decision == "approve" else "rejected")
    return {"run": service.get(rid, tid), "approval": st}


@app.post("/api/runs/{rid}/approve")
def approve_run(rid: str, body: ReviewDecision, request: Request) -> dict[str, Any]:
    return _review(rid, "approve", body, request)


@app.post("/api/runs/{rid}/reject")
def reject_run(rid: str, body: ReviewDecision, request: Request) -> dict[str, Any]:
    return _review(rid, "reject", body, request)


# ---------------------------------------------------------------------- live events
def _sse(ev: dict[str, Any]) -> str:
    return f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n"


@app.get("/api/runs/{rid}/events")
async def run_events(rid: str, request: Request, last_event_id: str | None = Header(None)) -> StreamingResponse:
    """Replays stored events after Last-Event-ID, then streams live ones until the run ends. Works from any
    API replica: events are read from the run store and wake-ups come through the fan-out (Redis Streams)."""
    _run(rid, tenant(request))
    after = int(last_event_id) if last_event_id and last_event_id.isdigit() else -1

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        stop = threading.Event()
        it = service.rt.follow(rid, after, heartbeat_s=10, stop=stop)
        try:
            while True:
                ev = await asyncio.to_thread(next, it, StopIteration)
                if ev is StopIteration:
                    break
                yield ": keep-alive\n\n" if ev is None else _sse(ev)
            yield "event: eof\ndata: {}\n\n"
        finally:
            stop.set()

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
