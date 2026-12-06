"""Command line.

  horizon run                         full pipeline on data/rfp/horizon.yaml
  horizon revise "cut budget to $6M"  NL revised requirement -> typed diff -> confirm -> re-run + change report
  horizon revise --file data/rfp/revisions/budget_6m.yaml   apply a prepared revision
  horizon graph                       print the orchestration graph (Mermaid)
  horizon replay                      re-run from recorded LLM responses only (no API keys, $0)
  horizon serve                       HTTP API + live event stream for the web console (port 8000)
  horizon stability --runs 3          run the brief N times and report a stability score (replay or live)
Env: HORIZON_PROFILE=budget|deepseek-only   HORIZON_LLM_MODE=live|replay|refresh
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


def run_stability(rfp, runs: int, mode: str, label: str = "stab") -> tuple[dict, list[Path]]:
    """Run the pipeline `runs` times, score agreement across runs, write the score into every manifest."""
    from datetime import datetime

    from .config import RUNS
    from .events import EventBus
    from .quality.stability import snapshot_from_run, stability_score, write_into_manifests
    from .service import Run, execute

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dirs = []
    for i in range(runs):
        rid = f"{stamp}-{label}{i + 1}"
        run = Run(
            id=rid, dir=RUNS / rid, kind="base", mode=mode, bus=EventBus(sink=RUNS / rid / "events.jsonl", echo=False)
        )
        execute(run, rfp)
        dirs.append(run.dir)
    result = stability_score([snapshot_from_run(d) for d in dirs])
    result["mode"] = mode
    write_into_manifests(dirs, result)
    out = RUNS / f"{stamp}-stability.json"
    out.write_text(json.dumps({**result, "runs_dirs": [d.name for d in dirs]}, indent=1))
    return result, dirs


def cmd_stability(a):
    from .config import SETTINGS
    from .rfp import load_rfp

    mode = a.mode or SETTINGS.llm_mode
    result, dirs = run_stability(load_rfp(Path(a.rfp) if a.rfp else None), a.runs, mode)
    print(f"\n=== STABILITY over {result['runs']} {mode} runs ===")
    print(f"score       : {result['score']:.3f}  (1.0 = identical decisions, numbers and headline)")
    for k, v in result["components"].items():
        print(f"  {k:<10}: {v:.3f}")
    print(
        f"majority    : levers {result['majority']['lever_categories']} "
        f"(agreement {result['majority']['lever_agreement']:.0%})"
    )
    print(f"runs        : {', '.join(d.name for d in dirs)}  (score written into each manifest.json)")


def cmd_serve(a):
    import uvicorn

    uvicorn.run("horizon_rfp_agents.api:app", host=a.host, port=a.port, log_level="info")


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
    sb = sub.add_parser("stability", help="run N times and report a run-to-run stability score")
    sb.add_argument("--runs", type=int, default=3)
    sb.add_argument("--mode", choices=["live", "replay", "refresh"], default=None)
    sb.add_argument("--rfp")
    sb.set_defaults(fn=cmd_stability)
    sv = sub.add_parser("serve", help="HTTP API for the web console")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(fn=cmd_serve)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main(sys.argv[1:])
