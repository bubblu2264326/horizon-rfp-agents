"""Deck renderers: one ``DeckSpec`` -> native PPTX (charts + builds) and a self-contained animated HTML deck.

    from horizon_rfp_agents.render import render_run
    render_run(Path("runs/<id>"))            # re-render deck.pptx + deck.html + deck_qa.json from a run folder

CLI:  uv run python -m horizon_rfp_agents.render runs/<id> [--out DIR] [--screenshots] [--no-builds]
"""

from __future__ import annotations

import contextlib
import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .extras import DeckExtras, load_extras
from .spec import DeckSpec, build_spec

__all__ = [
    "DeckExtras",
    "DeckSpec",
    "build_spec",
    "load_extras",
    "load_run_spec",
    "refresh_deck",
    "render_outputs",
    "render_run",
]


def load_run_spec(run_dir: Path) -> DeckSpec:
    """Rebuild the deck spec from a finished run folder (slides.json, facts.json, business_case.json, rfp.json)."""
    from ..evidence import EvidencePack
    from ..realism import assess
    from ..state import RFP, Fact

    run_dir = Path(run_dir)
    slides = json.loads((run_dir / "slides.json").read_text())
    rfp = RFP.model_validate(json.loads((run_dir / "rfp.json").read_text()))
    facts = {k: Fact.model_validate(v) for k, v in json.loads((run_dir / "facts.json").read_text()).items()}
    bc = json.loads((run_dir / "business_case.json").read_text())
    extras = load_extras(run_dir, facts=facts)
    man = run_dir / "manifest.json"
    if extras.seasonality and not extras.seasonality.programme_start and man.exists():
        created = json.loads(man.read_text()).get("created_utc", "")[:10]
        with contextlib.suppress(ValueError):  # programme starts the month after the run
            d = date.fromisoformat(created)
            extras.seasonality.programme_start = (d.replace(day=1) + timedelta(days=32)).replace(day=1)
    return build_spec(slides, rfp, facts, bc, assess(rfp), EvidencePack(), extras)


def render_outputs(
    spec: DeckSpec,
    out_dir: Path,
    builds: bool | None = None,
    screenshots: bool = False,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    """Write deck.pptx, deck.html and deck_qa.json (and optional PNGs) for a spec. Returns the QA report."""
    from .html_renderer import render_html
    from .pptx_renderer import PptxRenderer
    from .qa import run_qa

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pptx = PptxRenderer(spec, builds).render(out_dir / "deck.pptx")
    html = render_html(spec, out_dir / "deck.html")
    _story(spec, out_dir, Path(run_dir) if run_dir else out_dir)
    report = run_qa(spec, pptx, html, png_dir=(out_dir / "deck_png") if screenshots else None)
    (out_dir / "deck_qa.json").write_text(json.dumps(report, indent=1))
    return report


def _story(spec: DeckSpec, out_dir: Path, run_dir: Path) -> None:
    """The animated walkthrough (story.html) beside the deck. Best effort: a missing fact drops a scene, not the run."""
    from .story import render_story

    try:
        render_story(spec, run_dir, out_dir / "story.html")
    except Exception as e:  # the deck is the deliverable; the walkthrough is a companion
        print(f"[story] skipped: {e}")


def refresh_deck(run_dir: Path) -> bool:
    """Best-effort re-render of a finished run's deck from its folder (e.g. once compliance.json exists).

    Never raises: the run's artefacts already exist; this only adds the appendix / updated review status."""
    try:
        run_dir = Path(run_dir)
        if not (run_dir / "slides.json").exists():
            return False
        shots = os.environ.get("HORIZON_DECK_SCREENSHOTS", "0").lower() in ("1", "true", "yes", "on")
        render_run(run_dir, screenshots=shots)
        return True
    except Exception as e:
        print(f"[deck] refresh skipped: {e}")
        return False


def render_run(run_dir: Path, out_dir: Path | None = None, builds: bool | None = None, screenshots: bool = False):
    return render_outputs(load_run_spec(run_dir), out_dir or Path(run_dir), builds, screenshots, run_dir=run_dir)
