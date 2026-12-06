"""Shared text helpers for gates and critics: which strings on a slide are checked, sentence and atomic splits."""

from __future__ import annotations

import re

from ..facts import PLACEHOLDER, render_text
from ..state import Fact, GhostDeck, Slide

WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def slide_texts(slide: Slide) -> list[tuple[str, str]]:
    """(where, raw text) for every client-visible string on a slide: title, takeaway, headings, bullets, flags."""
    c = slide.content
    if not c:
        return []
    out = [("title", c.title), ("takeaway", c.takeaway)]
    for side in ("left", "right"):
        b = getattr(c, side)
        if b:
            out.append((f"{side}.heading", b.heading))
            out += [(f"{side}.bullet{i + 1}", t) for i, t in enumerate(b.bullets)]
    # Flags print in the slide footer, so they obey the same number, scope and language rules.
    out += [(f"flag{i + 1}", t) for i, t in enumerate(c.assumption_flags)]
    return out


def claim_texts(slide: Slide) -> list[tuple[str, str]]:
    """Statements that make claims (title, takeaway, bullets) - headings and flags are labels, not claims."""
    return [(w, t) for w, t in slide_texts(slide) if not w.endswith("heading") and not w.startswith("flag")]


def rendered(text: str, facts: dict[str, Fact]) -> str:
    return render_text(text or "", facts)[0]


def fact_keys(text: str) -> list[str]:
    return PLACEHOLDER.findall(text or "")


def words(text: str) -> list[str]:
    return WORD.findall(PLACEHOLDER.sub(" N ", text or ""))


_ABBREV = re.compile(r"\b(e\.g|i\.e|vs|etc|approx|incl|excl|no)\.", re.I)
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z{])|;\s+|\s+[-–—]\s+|,\s+(?:while|whereas|but)\s+|\s+(?:while|whereas)\s+")


def atomic_claims(text: str) -> list[str]:
    """Split a statement into atomic claims (FActScore-style decomposition, deterministic).

    Splits on sentence ends, semicolons, dashes and contrastive conjunctions; drops fragments under four words
    (they are not checkable claims on their own and are folded back into the previous piece).
    """
    t = _ABBREV.sub(lambda m: m.group(0).replace(".", "․"), (text or "").strip())
    parts = [p.strip().replace("․", ".") for p in _SPLIT.split(t) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        if out and len(words(p)) < 4:
            out[-1] = f"{out[-1]}; {p}"
        else:
            out.append(p)
    return out or ([text.strip()] if text and text.strip() else [])


def body_slides(slides: list[Slide]) -> list[Slide]:
    """Slides that carry the argument: not the title slide, not appendix/traceability."""
    return [s for s in slides if not is_title(s.plan) and not is_appendix(s.plan)]


def is_title(plan) -> bool:
    return plan.layout == "title"


def is_appendix(plan) -> bool:
    return plan.chart == "traceability_table" or "appendix" in (plan.title + " " + plan.must_prove).lower()


def ghost_titles(ghost: GhostDeck) -> list[tuple[str, str]]:
    return [(p.id, p.title) for p in ghost.slides]
