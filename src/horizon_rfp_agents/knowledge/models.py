"""Typed records of the knowledge layer: documents, chunks, filters and search hits."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

RELIABILITY_ORDER = "ABCD"  # A strongest ... D weakest


class DocMeta(BaseModel):
    """Provenance carried by every chunk of a document (also rendered into the contextual header)."""

    title: str = ""
    publisher: str = ""
    year: int | None = None
    geography: str = ""
    source_type: str = ""  # academic | industry_body | company_report | media | vendor | analyst | government | client
    reliability: str = "C"  # A-D, see data/evidence/README.md
    url: str = ""
    topics: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)  # evidence items citing this document
    language: str = ""


class Document(BaseModel):
    doc_id: str  # content hash of the cleaned text: identical texts are stored and embedded once
    collection: str = "evidence"  # evidence | client | <custom>; pruning and filtering work per collection
    source_keys: list[str] = Field(default_factory=list)  # e.g. evidence:DB-19, file:/abs/path.pdf
    meta: DocMeta = Field(default_factory=DocMeta)
    text: str  # cleaned text; chunk offsets index into this string
    index_hash: str = ""  # hash of text + header-relevant metadata + chunker + model: changes force a re-embed


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    seq: int
    start: int  # character offsets into Document.text
    end: int
    section: str = ""  # heading path / page / sheet
    text: str  # verbatim slice of Document.text (quotable)
    header: str = ""  # contextual header prepended for embedding and BM25, never part of quotes

    @property
    def indexed_text(self) -> str:
        return f"{self.header}\n{self.text}" if self.header else self.text


class Filters(BaseModel):
    """Metadata filters. All given conditions must hold (AND); list values match any (OR)."""

    geography: str | None = None  # case-insensitive substring, e.g. "UK", "Saudi"
    min_reliability: str | None = None  # "B" keeps A and B
    reliability: list[str] | None = None
    source_type: list[str] | None = None
    year_min: int | None = None
    year_max: int | None = None
    topics: list[str] | None = None
    collection: list[str] | None = None
    evidence_ids: list[str] | None = None

    def reliability_set(self) -> set[str] | None:
        allowed: set[str] | None = None
        if self.min_reliability:
            cut = RELIABILITY_ORDER.find(self.min_reliability.upper())
            allowed = set(RELIABILITY_ORDER[: cut + 1]) if cut >= 0 else set()
        if self.reliability:
            given = {r.upper() for r in self.reliability}
            allowed = given if allowed is None else allowed & given
        return allowed

    def match(self, doc: Document) -> bool:
        m = doc.meta
        if self.geography and self.geography.lower() not in m.geography.lower():
            return False
        rel = self.reliability_set()
        if rel is not None and m.reliability.upper() not in rel:
            return False
        if self.source_type and m.source_type not in self.source_type:
            return False
        if self.year_min is not None and (m.year is None or m.year < self.year_min):
            return False
        if self.year_max is not None and (m.year is None or m.year > self.year_max):
            return False
        if self.topics and not set(self.topics) & set(m.topics):
            return False
        if self.collection and doc.collection not in self.collection:
            return False
        return not (self.evidence_ids and not set(self.evidence_ids) & set(m.evidence_ids))

    def is_empty(self) -> bool:
        return not any(v not in (None, [], "") for v in self.model_dump().values())


class QuoteSpan(BaseModel):
    evidence_id: str
    start: int  # offsets into Document.text
    end: int


class SearchHit(BaseModel):
    chunk_id: str
    doc_id: str
    text: str
    start: int
    end: int
    section: str = ""
    collection: str = ""
    meta: DocMeta
    score: float  # final score (RRF, or reranker score when reranking is on)
    ranks: dict[str, int | None] = Field(default_factory=dict)  # per-retriever rank (1-based) or None
    quote_spans: list[QuoteSpan] = Field(default_factory=list)  # evidence quotes located inside this chunk

    @property
    def evidence_ids(self) -> list[str]:
        return self.meta.evidence_ids

    def cite(self) -> str:
        m = self.meta
        who = m.publisher or m.title
        ids = ",".join(m.evidence_ids) or self.doc_id[:10]
        return f"[{ids}] {who} ({m.year or 'n.d.'}), {m.geography or 'n/a'}, reliability {m.reliability}"

    def to_public(self) -> dict[str, Any]:
        d = self.model_dump()
        d["citation"] = self.cite()
        return d
