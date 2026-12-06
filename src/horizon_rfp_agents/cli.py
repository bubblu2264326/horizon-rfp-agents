"""Command line.

  horizon run                         full pipeline on data/rfp/horizon.yaml
  horizon revise "cut budget to $6M"  NL revised requirement -> typed diff -> confirm -> re-run + change report
  horizon revise --file data/rfp/revisions/budget_6m.yaml   apply a prepared revision
  horizon graph                       print the orchestration graph (Mermaid)
  horizon replay                      re-run from recorded LLM responses only (no API keys, $0)
  horizon serve                       HTTP API + live event stream for the web console (port 8000)
  horizon audit verify <run>          check the run's hash-chained audit log (exit 1 if tampered)
  horizon compliance <run>            print the run's AI register / compliance report
  horizon approve|reject <run> --reviewer NAME [--note ...]   human release gate
  horizon api [--host --port]         production API entrypoint (same app; binds 0.0.0.0 by default)
  horizon worker [--concurrency N]    consume the run queue (needs DATABASE_URL); /healthz + /metrics on :9100
  horizon migrate                     apply database migrations (DATABASE_URL)
  horizon apikey [--tenant T]         mint an API key and print its HORIZON_API_KEYS entry
Env: HORIZON_PROFILE=budget|deepseek-only   HORIZON_LLM_MODE=live|replay|refresh
     HORIZON_RESIDENCY=global|gcc|gcc-sa  HORIZON_TENANT  HORIZON_REQUIRE_APPROVAL=1  (docs/compliance.md)
     runtime backends (DATABASE_URL, REDIS_URL, OBJECT_STORE, ...): see docs/runtime.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml


def _run(rfp, kind: str, baseline: Path | None = None, mode: str | None = None) -> Path:
    from .config import RUNS, SETTINGS
    from .events import EventBus
    from .service import Run, execute, new_run_id

    rid = new_run_id(kind)
    run = Run(
        id=rid,
        dir=RUNS / rid,
        kind=kind,
        mode=mode or SETTINGS.llm_mode,
        baseline=baseline.name if baseline else None,
        bus=EventBus(sink=RUNS / rid / "events.jsonl"),
    )
    m = execute(run, rfp)
    out, c = run.dir, m["cost"]
    print("\n=== RUN COMPLETE ===")
    print(f"output      : {out}")
    print(f"deck        : {out / 'deck.pptx'}   trace: {out / 'trace.html'}")
    print(
        f"QA rounds   : {m['qa_rounds']}   final gates: "
        f"{sum(m['final_gates'].values())}/{len(m['final_gates'])} passed   open issues: {m['unresolved_issues']}"
    )
    print(f"LLM calls   : {c['calls']} ({c['cache_hits']} cached, {c['repairs']} repairs, {c['fallbacks']} fallbacks)")
    print(
        f"cost        : ${c['usd_paid']:.4f} paid   (${c['usd_list_price']:.4f} at list prices)   "
        f"wall clock {c['wall_clock_s']}s"
    )
    if (out / "compliance.json").exists():
        comp = json.loads((out / "compliance.json").read_text())
        sl = comp["slide"]
        print(
            f"compliance  : residency {sl['residency']}, regions {sl['processing_regions']}, "
            f"{sl['redactions_total']} redactions, {sl['policy_refusals']} refusals, review {sl['human_review']}"
        )
    if (out / "change_report.json").exists():
        ch = json.loads((out / "change_report.json").read_text())
        print(
            f"change vs {ch['baseline']}: changed {[x['id'] for x in ch['changed']]}, "
            f"unchanged {len(ch['unchanged'])}, "
            f"added {ch['added']}, removed {ch['removed']}"
        )
    return out


def _latest() -> Path | None:
    from .config import RUNS

    f = RUNS / "LATEST"
    return RUNS / f.read_text().strip() if f.exists() else None


def cmd_run(a):
    from .rfp import load_rfp

    _run(load_rfp(Path(a.rfp) if a.rfp else None), "base")


def cmd_revise(a):
    from .revision import baseline_rfp, propose_diff
    from .rfp import apply_diff, save_rfp
    from .state import RequirementDiff

    base_dir = Path(a.baseline) if a.baseline else _latest()
    rfp = baseline_rfp(base_dir)
    if a.file:
        diff = RequirementDiff.model_validate(yaml.safe_load(Path(a.file).read_text()))
    else:
        diff = propose_diff(rfp, a.text)
    print("\nProposed change set:\n" + json.dumps(diff.model_dump(), indent=1))
    if diff.out_of_scope:
        print("\nFlagged as out of scope / conflicting:", diff.out_of_scope)
    if not a.yes and input("\nApply this change and re-run? [y/N] ").strip().lower() != "y":
        print("Aborted.")
        return
    new = apply_diff(rfp, diff, version=f"{rfp.version}+rev")
    from .config import RUNS

    RUNS.mkdir(exist_ok=True)
    save_rfp(new, RUNS / "last_revision_rfp.yaml")
    _run(new, "revised", base_dir)


def cmd_graph(a):
    from .graph import Pipeline

    print(Pipeline().build().get_graph().draw_mermaid())


def cmd_replay(a):
    from .rfp import load_rfp

    _run(load_rfp(Path(a.rfp) if a.rfp else None), "base", mode="replay")


def _run_path(ref: str) -> Path:
    from .config import RUNS

    p = Path(ref)
    if p.is_dir():
        return p
    if ref == "latest" and _latest():
        return _latest()  # type: ignore[return-value]
    return RUNS / ref


def cmd_audit(a):
    from .compliance.audit import verify_run

    res = verify_run(_run_path(a.run))
    print(json.dumps(res.to_json(), indent=1))
    if not res.ok:
        sys.exit(1)


def cmd_compliance(a):
    f = _run_path(a.run) / ("compliance.json" if a.json else "compliance.md")
    if not f.exists():
        sys.exit(f"no compliance report in {f.parent}")
    print(f.read_text())


def cmd_review(a):
    from .compliance.approval import ApprovalError, decide

    try:
        st = decide(_run_path(a.run), a.decision, a.reviewer, a.note or "")
    except ApprovalError as e:
        sys.exit(str(e))
    print(json.dumps(st, indent=1))


def cmd_serve(a):
    import uvicorn

    uvicorn.run("horizon_rfp_agents.api:app", host=a.host, port=a.port, log_level="info")


def cmd_api(a):
    import uvicorn

    from .runtime import RuntimeSettings
    from .runtime.logs import setup_logging

    rs = RuntimeSettings.from_env()
    setup_logging(rs.log_format, rs.log_level)
    uvicorn.run(
        "horizon_rfp_agents.api:app",
        host=a.host,
        port=a.port,
        log_config=None,  # keep our (JSON) logging
        proxy_headers=True,
        timeout_graceful_shutdown=a.graceful_timeout,
    )


def cmd_worker(a):
    from .runtime import RuntimeSettings, build_runtime, metrics
    from .runtime.logs import setup_logging
    from .runtime.tracing import setup_tracing
    from .runtime.worker import Worker

    rs = RuntimeSettings.from_env()
    setup_logging(rs.log_format, rs.log_level)
    setup_tracing("horizon-worker", rs.otel_endpoint)
    rt = build_runtime(rs)
    metrics.bind_runtime(rt)
    w = Worker(rt, a.concurrency)
    port = w.serve_http(a.metrics_port)
    print(f"worker {w.id}: concurrency {w.concurrency}, /healthz and /metrics on :{port}", flush=True)
    try:
        w.run()
    finally:
        rt.close()


def cmd_migrate(a):
    from .runtime import RuntimeSettings, build_runtime, db

    rs = RuntimeSettings.from_env()
    if not rs.database_url:
        sys.exit("DATABASE_URL is not set: the filesystem store needs no migrations")
    rt = build_runtime(rs)
    try:
        db.migrate(rt.engine, a.revision)
        with rt.checkpointer() as cp:  # creates the LangGraph checkpoint tables
            if cp is not None and hasattr(cp, "setup"):
                cp.setup()
        cur, head = db.schema_status(rt.engine)
        print(f"database schema at {cur} (head {head}); checkpoint tables ready")
    finally:
        rt.close()


def cmd_apikey(a):
    from .runtime.auth import new_key

    key, entry = new_key(a.tenant)
    print(f"API key (give to the client, shown once): {key}")
    print(f"HORIZON_API_KEYS entry (comma-separate several): {entry}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="horizon", description="Multi-agent RFP response system")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--rfp")
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("revise")
    v.add_argument("text", nargs="?", default="")
    v.add_argument("--file")
    v.add_argument("--baseline")
    v.add_argument("--yes", action="store_true")
    v.set_defaults(fn=cmd_revise)
    g = sub.add_parser("graph")
    g.set_defaults(fn=cmd_graph)
    rp = sub.add_parser("replay")
    rp.add_argument("--rfp")
    rp.set_defaults(fn=cmd_replay)
    sv = sub.add_parser("serve", help="HTTP API for the web console")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(fn=cmd_serve)
    au = sub.add_parser("audit", help="audit log tools")
    au_sub = au.add_subparsers(dest="audit_cmd", required=True)
    av = au_sub.add_parser("verify", help="verify a run's hash-chained audit log")
    av.add_argument("run", help="run id, run folder, or 'latest'")
    av.set_defaults(fn=cmd_audit)
    co = sub.add_parser("compliance", help="print a run's compliance report")
    co.add_argument("run")
    co.add_argument("--json", action="store_true")
    co.set_defaults(fn=cmd_compliance)
    for name in ("approve", "reject"):
        rv = sub.add_parser(name, help=f"{name} a run awaiting human approval")
        rv.add_argument("run")
        rv.add_argument("--reviewer", required=True)
        rv.add_argument("--note", default="")
        rv.set_defaults(fn=cmd_review, decision=name)

    ap = sub.add_parser("api", help="production HTTP API (FastAPI under uvicorn)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--graceful-timeout", type=int, default=30, help="seconds to finish open requests on SIGTERM")
    ap.set_defaults(fn=cmd_api)
    wk = sub.add_parser("worker", help="run queue consumer")
    wk.add_argument("--concurrency", type=int, default=None, help="parallel runs (default HORIZON_WORKER_CONCURRENCY)")
    wk.add_argument("--metrics-port", type=int, default=None, help="default HORIZON_WORKER_METRICS_PORT or 9100")
    wk.set_defaults(fn=cmd_worker)
    mg = sub.add_parser("migrate", help="apply database migrations")
    mg.add_argument("--revision", default="head")
    mg.set_defaults(fn=cmd_migrate)
    ak = sub.add_parser("apikey", help="mint an API key")
    ak.add_argument("--tenant", default="default")
    ak.set_defaults(fn=cmd_apikey)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main(sys.argv[1:])
