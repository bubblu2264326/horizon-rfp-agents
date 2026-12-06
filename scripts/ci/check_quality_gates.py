#!/usr/bin/env python3
"""Replay-eval quality gate: compare a finished run against eval/quality-baseline.json.

The CI job runs `horizon replay` (recorded model responses, $0, deterministic), then this script.
It fails the build if any quality signal regresses: a gate that used to pass now fails, open issues
appear, grounding drops, the deck changes size, or the replay touched a live model.

Reads only the run's output files (status.json, manifest.json, gates.json, slides.json), so it does
not import the application and keeps working as the code evolves.

Usage: python scripts/ci/check_quality_gates.py [--run-dir runs/<id>] [--baseline eval/quality-baseline.json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path


def load(p: Path):
    return json.loads(p.read_text())


def latest_run(runs: Path) -> Path:
    # Only the run the replay just wrote (runs/LATEST). Never fall back to "newest directory": a failed
    # replay would then be judged on a stale, committed run and pass.
    marker = runs / "LATEST"
    if not marker.exists():
        sys.exit(f"{marker} not found: the replay did not finish, or pass --run-dir explicitly")
    return runs / marker.read_text().strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", type=Path)
    ap.add_argument("--runs", type=Path, default=Path("runs"))
    ap.add_argument("--baseline", type=Path, default=Path("eval/quality-baseline.json"))
    a = ap.parse_args()

    run = a.run_dir or latest_run(a.runs)
    b = load(a.baseline)
    status = load(run / "status.json")
    manifest = load(run / "manifest.json")
    rounds = load(run / "gates.json")
    final = rounds[-1] if rounds and isinstance(rounds[0], list) else rounds
    slides = load(run / "slides.json")
    cost = manifest.get("cost", {})

    blocking_failed = [g["gate"] for g in final if g.get("blocking") and not g.get("passed")]
    advisory_failed = [g["gate"] for g in final if not g.get("blocking") and not g.get("passed")]
    g1 = next((g for g in final if g["gate"] == "G1"), {})
    m = re.search(r"(\d+)/(\d+) evidenced claims verified", g1.get("details", ""))
    grounding = int(m.group(1)) / int(m.group(2)) if m and int(m.group(2)) else None
    n_slides = len(slides) if isinstance(slides, list) else len(slides.get("slides", []))

    checks: list[tuple[str, str, str, bool]] = []  # (name, actual, expected, ok)

    def add(name: str, actual, expected: str, ok: bool) -> None:
        checks.append((name, str(actual), expected, ok))

    allowed = b["status"] if isinstance(b["status"], list) else [b["status"]]
    add("run status", status.get("status"), f"in {allowed}", status.get("status") in allowed)
    add("gates evaluated", len(final), f">= {b['gates_total_min']}", len(final) >= b["gates_total_min"])
    if b.get("all_blocking_gates_pass", True):
        add("blocking gates failed", ",".join(blocking_failed) or "none", "none", not blocking_failed)
    add(
        "advisory gates failed",
        ",".join(advisory_failed) or "none",
        f"<= {b['advisory_gates_failed_max']}",
        len(advisory_failed) <= b["advisory_gates_failed_max"],
    )
    open_issues = manifest.get("unresolved_issues", 0)
    add("open issues", open_issues, f"<= {b['open_issues_max']}", open_issues <= b["open_issues_max"])
    qa = manifest.get("qa_rounds", 0)
    add("QA rounds", qa, f"<= {b['qa_rounds_max']}", qa <= b["qa_rounds_max"])
    add("slides", n_slides, f"{b['slides_min']}..{b['slides_max']}", b["slides_min"] <= n_slides <= b["slides_max"])
    add(
        "grounding (G1)",
        f"{grounding:.1%}" if grounding is not None else "n/a",
        f">= {b['grounding_ratio_min']:.0%}",
        grounding is not None and grounding >= b["grounding_ratio_min"],
    )
    paid = cost.get("usd_paid", 0) or 0
    add("USD paid", paid, f"<= {b['usd_paid_max']}", paid <= b["usd_paid_max"])
    failures = cost.get("failures", 0)
    add("LLM failures", failures, f"<= {b['llm_failures_max']}", failures <= b["llm_failures_max"])
    live = cost.get("live_calls", 0)
    add("live LLM calls", live, f"<= {b['llm_live_calls_max']}", live <= b["llm_live_calls_max"])

    ok = all(c[3] for c in checks)
    lines = [
        f"### Replay eval: {'PASS' if ok else 'FAIL'} ({run.name})",
        "",
        "| check | actual | expected | |",
        "|---|---|---|---|",
        *[f"| {n} | {act} | {exp} | {'ok' if good else '**REGRESSION**'} |" for n, act, exp, good in checks],
    ]
    report = "\n".join(lines)
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as fh:
            fh.write(report + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
