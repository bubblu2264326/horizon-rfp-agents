"""Integration point for the Research agent: top-k evidence instead of the whole pack.

``evidence_block`` returns exactly ``ev.catalogue(items)`` while ``HORIZON_RETRIEVAL`` is off (the
default), so prompts - and therefore the recorded LLM cache keys used by ``horizon replay`` - are
unchanged. When on, it returns the catalogue lines of the k most relevant evidence items (ranked by
hybrid search over the cached sources, best first to avoid burying them mid-context) plus short
verbatim source excerpts around each item's quote. Excerpts are slices of the cached source text, so a
quote copied from them still passes gate G1. Any retrieval failure falls back to the full catalogue.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .settings import retrieval_enabled

if TYPE_CHECKING:
    from ..evidence import EvidencePack
    from ..state import Evidence

log = logging.getLogger(__name__)

EXCERPT_CHARS = 700


def _excerpt(text: str, start: int, end: int, chunk_start: int) -> str:
    """Window of the chunk centred on the quote span (offsets are document-level)."""
    s, e = start - chunk_start, end - chunk_start
    pad = max(0, (EXCERPT_CHARS - (e - s)) // 2)
    a, b = max(0, s - pad), min(len(text), e + pad)
    return ("..." if a > 0 else "") + text[a:b].strip() + ("..." if b < len(text) else "")


def evidence_block(
    ev: EvidencePack,
    query: str,
    items: list[Evidence] | None = None,
    k: int = 15,
    excerpts: int = 6,
    knowledge=None,
    region: str | None = None,
) -> str:
    """Evidence text for a Research prompt. ``region`` (e.g. "GCC") re-orders the retrieved top-k with
    the pack's own region preference (in-region, then global, then other), as ``by_topics`` does."""
    if not retrieval_enabled():
        return ev.catalogue(items)
    try:
        from . import get_knowledge

        kb = knowledge or get_knowledge()
        allowed = [e.id for e in items] if items else None
        hits = kb.evidence_for(query, k=k, evidence_ids=allowed) if allowed else kb.evidence_for(query, k=k)
    except Exception as e:  # retrieval must never break a run
        log.warning("retrieval failed (%s: %s); using the full evidence catalogue", type(e).__name__, e)
        return ev.catalogue(items)
    selected = [ev.get(h.evidence_id) for h in hits if ev.get(h.evidence_id)]
    if region and hasattr(ev, "prefer_region"):
        selected = ev.prefer_region(selected, region)
    if not selected:
        return ev.catalogue(items)
    out = [ev.catalogue(selected)]
    shown: set[str] = set()
    ex_lines: list[str] = []
    for h in hits:
        if len(ex_lines) >= excerpts or h.hit.chunk_id in shown or not ev.get(h.evidence_id):
            continue
        shown.add(h.hit.chunk_id)
        span = next((s for s in h.hit.quote_spans if s.evidence_id == h.evidence_id), None)
        text = (
            _excerpt(h.hit.text, span.start, span.end, h.hit.start)
            if span
            else h.hit.text[:EXCERPT_CHARS].strip() + ("..." if len(h.hit.text) > EXCERPT_CHARS else "")
        )
        sec = f", {h.hit.section}" if h.hit.section else ""
        ex_lines.append(f"[{h.evidence_id}] source excerpt{sec}:\n    {' '.join(text.split())}")
    if ex_lines:
        out.append(
            "SOURCE EXCERPTS (retrieved from the cached sources of the items above; a quote may also be "
            "copied verbatim from an excerpt of the SAME item id):\n" + "\n".join(ex_lines)
        )
    return "\n\n".join(out)
