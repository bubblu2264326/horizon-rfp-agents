"""Evidence pack: loading, full-text search (SQLite FTS5) and quote verification (gate G1)."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import yaml

from .config import DATA
from .state import Evidence

EV_DIR = DATA / "evidence"

_TRANS = str.maketrans(
    {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", " ": " ", " ": " ", " ": " "}
)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").translate(_TRANS)).strip()


class EvidencePack:
    def __init__(self, path: Path | None = None):
        p = path or EV_DIR / "evidence.yaml"
        raw = yaml.safe_load(p.read_text()) if p.exists() else []
        self.items: dict[str, Evidence] = {}
        for r in raw:
            r = {k: v for k, v in r.items() if v is not None or k in ("value", "low", "high", "year")}
            self.items[r["id"]] = Evidence.model_validate(r)
        self._sources: dict[str, str] = {}  # normalised source text, loaded on first use
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute("CREATE VIRTUAL TABLE ev USING fts5(id UNINDEXED, claim, quote, topics, publisher)")
        self._db.executemany(
            "INSERT INTO ev VALUES (?,?,?,?,?)",
            [(e.id, e.claim, e.quote, " ".join(e.topics), e.publisher) for e in self.items.values()],
        )

    def __contains__(self, eid: str) -> bool:
        return eid in self.items

    def get(self, eid: str) -> Evidence | None:
        return self.items.get(eid)

    def source_text(self, eid: str) -> str:
        if eid not in self._sources:
            e = self.items.get(eid)
            f = EV_DIR / e.source_file if e and e.source_file else None
            self._sources[eid] = norm(f.read_text(errors="ignore")) if f and f.exists() else ""
        return self._sources[eid]

    def search(self, query: str, k: int = 8) -> list[Evidence]:
        terms = " OR ".join(re.findall(r"[A-Za-z]{3,}", query))
        if not terms:
            return []
        rows = self._db.execute("SELECT id FROM ev WHERE ev MATCH ? ORDER BY rank LIMIT ?", (terms, k)).fetchall()
        return [self.items[r[0]] for r in rows]

    def by_topics(self, topics: list[str]) -> list[Evidence]:
        t = set(topics)
        return [e for e in self.items.values() if t & set(e.topics)]

    def verify_quote(self, eid: str | None, quote: str | None) -> tuple[bool, str]:
        """True if `quote` appears verbatim (normalised) in the cached source of `eid`."""
        if not eid:
            return False, "no evidence id"
        e = self.items.get(eid)
        if not e:
            return False, f"unknown evidence id {eid}"
        if not quote or len(norm(quote)) < 12:
            return False, "quote missing or too short"
        q = norm(quote)
        src = self.source_text(eid)
        if src and q in src:
            return True, "matched cached source"
        if q in norm(e.quote):
            return True, "matched pack quote"
        return False, "quote not found in cached source"

    def catalogue(self, items: list[Evidence] | None = None) -> str:
        """Compact text listing of evidence for prompts."""
        lines = []
        for e in items or list(self.items.values()):
            val = "" if e.value is None else f" value={e.value}{e.unit}"
            lines.append(
                f"[{e.id}] ({e.source_type}, reliability {e.reliability}, {e.year}, {e.geography}) "
                f'{e.claim}{val}\n    QUOTE: "{e.quote}"'
            )
        return "\n".join(lines)
