"""Re-render a run's deck from its folder:  uv run python -m horizon_rfp_agents.render runs/<id> [options]."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import render_run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render deck.pptx + deck.html + deck_qa.json from a run folder")
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--out", type=Path, default=None, help="output folder (default: the run folder)")
    ap.add_argument("--screenshots", action="store_true", help="PNG per slide + browser layout checks (Chromium)")
    ap.add_argument("--no-builds", action="store_true", help="write the PPTX without click builds")
    a = ap.parse_args(argv)
    rep = render_run(a.run_dir, a.out, builds=False if a.no_builds else None, screenshots=a.screenshots)
    out = a.out or a.run_dir
    print(f"deck.pptx, deck.html, deck_qa.json -> {out}")
    print(f"QA: {'PASS' if rep['passed'] else 'FAIL'}  errors={rep['errors']} warnings={rep['warnings']}")
    for i in rep["issues"]:
        print(f"  [{i['severity']}] {i['slide']} {i['check']}: {i['detail']}")
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
