"""Deck renderers: one ``DeckSpec`` -> native PPTX (charts + builds) and a self-contained animated HTML deck.

    from horizon_rfp_agents.render import render_run
    render_run(Path("runs/<id>"))            # re-render deck.pptx + deck.html + deck_qa.json from a run folder

CLI:  uv run python -m horizon_rfp_agents.render runs/<id> [--out DIR] [--screenshots] [--no-builds]
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .extras import DeckExtras, load_extras
from .spec import DeckSpec, build_spec

__all__ = ["DeckExtras", "DeckSpec", "build_spec", "load_extras", "load_run_spec", "render_outputs", "render_run"]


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
    return build_spec(slides, rfp, facts, bc, assess(rfp), EvidencePack(), extras)


def render_outputs(
    spec: DeckSpec, out_dir: Path, builds: bool | None = None, screenshots: bool = False
) -> dict[str, Any]:
    """Write deck.pptx, deck.html and deck_qa.json (and optional PNGs) for a spec. Returns the QA report."""
    from .html_renderer import render_html
    from .pptx_renderer import PptxRenderer
    from .qa import run_qa

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pptx = PptxRenderer(spec, builds).render(out_dir / "deck.pptx")
    html = render_html(spec, out_dir / "deck.html")
    report = run_qa(spec, pptx, html, png_dir=(out_dir / "deck_png") if screenshots else None)
    (out_dir / "deck_qa.json").write_text(json.dumps(report, indent=1))
    return report


def render_run(run_dir: Path, out_dir: Path | None = None, builds: bool | None = None, screenshots: bool = False):
    return render_outputs(load_run_spec(run_dir), out_dir or Path(run_dir), builds, screenshots)
