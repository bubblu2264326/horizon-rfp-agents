"""Cleaning, structure-aware chunking and contextual chunk headers.

Chunks are verbatim slices of the cleaned document text (``doc.text[start:end] == chunk.text``), so any
quote an agent copies from a chunk also matches the cached source in gate G1. Context that helps search
(title, publisher, year, geography, reliability, section) lives in a separate header that is prepended
only for embedding and BM25 - the "contextual retrieval" idea (Anthropic, 2024) done deterministically.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from .models import Chunk, DocMeta

CHUNKER_VERSION = "v2"
TARGET_CHARS = 1000  # ~220 tokens: small enough to be precise, inside e5-small's 512-token window
MAX_CHARS = 1600
MIN_CHARS = 300
OVERLAP_MAX = 300  # the last unit (paragraph or sentence) of a chunk is repeated if it is this short

_TRANS = str.maketrans(
    {
        "\u2018": "'",  # curly single quotes, low-9 quote, prime
        "\u2019": "'",
        "\u201a": "'",
        "\u2032": "'",
        "\u201c": '"',  # curly double quotes, low-9 quote, double prime
        "\u201d": '"',
        "\u201e": '"',
        "\u2033": '"',
        "\u2010": "-",  # hyphen and dash variants, minus sign
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u00a0": " ",  # no-break, narrow no-break and thin spaces
        "\u202f": " ",
        "\u2009": " ",
        "\t": " ",
        "\f": "\n",
        "\r": "\n",
        "\u00ad": None,  # soft hyphen
        "\u200b": None,  # zero-width space
        "\ufeff": None,  # BOM
    }
)
_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_SENT = re.compile(r"(?<=[.!?؟])\s+")


def clean_text(text: str) -> str:
    """Normalise typography and whitespace but keep line and paragraph structure."""
    text = (text or "").translate(_TRANS)
    lines = [re.sub(r" {2,}", " ", ln).strip() for ln in text.split("\n")]
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------- quote location


def _norm_with_map(s: str) -> tuple[str, list[int]]:
    out: list[str] = []
    idx: list[int] = []
    in_ws = False
    for i, ch in enumerate(s):
        t = ch.translate(_TRANS)
        if not t:
            continue
        if t.isspace():
            if not in_ws and out:
                out.append(" ")
                idx.append(i)
            in_ws = True
            continue
        in_ws = False
        out.append(t)
        idx.append(i)
    while out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), idx


def find_normalized(haystack: str, needle: str) -> tuple[int, int] | None:
    """Locate ``needle`` in ``haystack`` under the evidence-pack normalisation (quotes, dashes, whitespace).

    Returns offsets into the *original* haystack, or None. Case-sensitive, like gate G1.
    """
    n, _ = _norm_with_map(needle)
    if not n:
        return None
    h, idx = _norm_with_map(haystack)
    pos = h.find(n)
    if pos < 0:
        return None
    return idx[pos], idx[pos + len(n) - 1] + 1


# ------------------------------------------------------------------------------------- chunking


@dataclass
class Block:
    """A structural unit produced by a loader: a page, a sheet, a section. Label becomes the section."""

    text: str
    label: str = ""


def join_blocks(blocks: list[Block]) -> tuple[str, list[tuple[int, str]]]:
    """Clean and join blocks into one document text plus a (start offset, label) section map."""
    parts: list[str] = []
    marks: list[tuple[int, str]] = []
    pos = 0
    for b in blocks:
        t = clean_text(b.text)
        if not t:
            continue
        if parts:
            pos += 2
        marks.append((pos, b.label))
        parts.append(t)
        pos += len(t)
    return "\n\n".join(parts), marks


def _units(text: str, protect: list[tuple[int, int]] | None = None) -> list[tuple[int, int, str | None]]:
    """Split into units (start, end, heading-or-None): paragraphs, or sentences of overlong paragraphs.

    ``protect`` spans (e.g. the evidence quotes of the document) are never cut: units they straddle are
    merged, so every protected span lies inside at least one chunk.
    """
    units: list[tuple[int, int, str | None]] = []
    for m in re.finditer(r"[^\n]+(?:\n[^\n]+)*", text):  # paragraphs = runs of non-blank lines
        s, e = m.start(), m.end()
        para = m.group(0)
        h = _HEADING.match(para.split("\n", 1)[0])
        if h and "\n" not in para:
            units.append((s, e, h.group(2).strip()))
            continue
        if e - s <= MAX_CHARS:
            units.append((s, e, None))
            continue
        cur = s
        for sm in _SENT.finditer(para):
            units.extend(_hard_split(text, cur, s + sm.start()))
            cur = s + sm.end()
        units.extend(_hard_split(text, cur, e))
    for ps, pe in sorted(protect or []):
        merged: list[tuple[int, int, str | None]] = []
        for u in units:
            if merged and merged[-1][1] > ps and u[0] < pe and merged[-1][0] < pe and u[1] > ps:
                prev = merged.pop()
                u = (prev[0], u[1], None)
            merged.append(u)
        units = merged
    return units


def _hard_split(text: str, s: int, e: int) -> list[tuple[int, int, None]]:
    out: list[tuple[int, int, None]] = []
    while e - s > MAX_CHARS:
        cut = text.rfind(" ", s + TARGET_CHARS, s + MAX_CHARS)
        cut = cut if cut > s else s + MAX_CHARS
        out.append((s, cut, None))
        s = cut + 1 if text[cut : cut + 1] == " " else cut
    if e > s:
        out.append((s, e, None))
    return out


def _section_at(marks: list[tuple[int, str]], pos: int) -> str:
    label = ""
    for start, lab in marks:
        if start > pos:
            break
        label = lab
    return label


def chunk_text(
    doc_id: str,
    text: str,
    marks: list[tuple[int, str]] | None = None,
    protect: list[tuple[int, int]] | None = None,
) -> list[Chunk]:
    """Greedy structure-aware packing of units into ~TARGET_CHARS chunks.

    A markdown heading starts a new chunk (unless the current one is still tiny) and becomes the section
    label; loader blocks (pages, sheets) supply section labels too. Trailing units worth up to
    OVERLAP_MAX characters are repeated at the start of the next chunk, so a statement on a boundary is
    retrievable (and quotable) from both sides.
    """
    marks = marks or []
    units = _units(text, protect)
    headings: list[str] = []  # heading in force at each unit
    current = ""
    for _, _, h in units:
        current = h if h is not None else current
        headings.append(current)

    chunks: list[Chunk] = []
    i, n = 0, len(units)
    must_reach = 0  # after an overlap, the chunk must include at least one new unit
    while i < n:
        j = max(i, must_reach)
        while j + 1 < n:
            _, nxt_e, nxt_h = units[j + 1]
            size_now = units[j][1] - units[i][0]
            if nxt_h is not None and size_now >= MIN_CHARS:
                break  # a heading opens a new chunk
            if nxt_e - units[i][0] > TARGET_CHARS and size_now >= MIN_CHARS // 2:
                break
            j += 1
        s, e = units[i][0], units[j][1]
        section = " > ".join(x for x in (_section_at(marks, s), headings[i]) if x)
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id[:16]}:{len(chunks):04d}",
                doc_id=doc_id,
                seq=len(chunks),
                start=s,
                end=e,
                section=section,
                text=text[s:e],
            )
        )
        if j + 1 >= n:
            break
        t = j + 1
        while t - 1 > i and units[t - 1][2] is None and units[j][1] - units[t - 1][0] <= OVERLAP_MAX:
            t -= 1
        if units[j + 1][2] is not None:
            t = j + 1  # never carry overlap into a new heading's section
        i, must_reach = t, j + 1
    return chunks


# ------------------------------------------------------------------------------------- contextual header


ContextWriter = Callable[[DocMeta, str, str], str]
"""(doc meta, document text, chunk text) -> one sentence situating the chunk. Optional, LLM-backed."""


def contextual_header(meta: DocMeta, section: str = "", extra: str = "") -> str:
    """Deterministic context line prepended to a chunk before embedding / BM25 indexing."""
    parts = []
    if meta.title:
        parts.append(f"Document: {meta.title}")
    if meta.publisher:
        parts.append(f"Publisher: {meta.publisher}")
    if meta.year:
        parts.append(f"Year: {meta.year}")
    if meta.geography:
        parts.append(f"Geography: {meta.geography}")
    if meta.source_type or meta.reliability:
        parts.append(f"Source: {meta.source_type or 'unknown'}, reliability {meta.reliability}")
    if meta.topics:
        parts.append("Topics: " + ", ".join(t.replace("_", " ") for t in meta.topics))
    if meta.evidence_ids:
        parts.append("Evidence: " + ", ".join(meta.evidence_ids))
    if section:
        parts.append(f"Section: {section}")
    head = " | ".join(parts)
    return f"{head}\n{extra.strip()}" if extra.strip() else head
