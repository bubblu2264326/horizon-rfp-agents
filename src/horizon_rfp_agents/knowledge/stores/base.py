"""Storage interface shared by the embedded (SQLite + numpy) and production (Postgres + pgvector) backends."""

from __future__ import annotations

import re
from typing import Any, Protocol

import numpy as np

from ..models import Chunk, Document, Filters

# Small English stop list: keeps OR-queries from matching every chunk on "the", "of", ...
STOP = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "which",
        "who",
        "why",
        "will",
        "with",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "than",
        "then",
        "there",
        "their",
        "our",
        "your",
        "we",
        "you",
        "they",
        "not",
        "no",
        "into",
        "about",
        "over",
        "under",
        "per",
        "vs",
    ]
)


def query_terms(q: str, max_terms: int = 32) -> list[str]:
    """Lower-cased word tokens (Unicode-aware, so Arabic works) minus stop words, de-duplicated."""
    seen: list[str] = []
    for t in re.findall(r"\w+", q.lower()):
        if (len(t) >= 2 or t.isdigit()) and t not in STOP and t not in seen:
            seen.append(t)
    return seen[:max_terms]


class KBStore(Protocol):
    """Everything the ingestion pipeline, retriever and knowledge graph need from a backend."""

    def ensure_model(self, model: str, dim: int) -> bool:
        """Record the embedding model; returns True if the index had to be reset (model/dim changed)."""
        ...

    def documents(self, collection: str | None = None) -> dict[str, dict[str, Any]]:
        """doc_id -> {index_hash, source_keys, collection}."""
        ...

    def get_document(self, doc_id: str) -> Document | None: ...

    def upsert_document(self, doc: Document, chunks: list[Chunk], vectors: np.ndarray) -> None: ...

    def set_source_keys(self, doc_id: str, source_keys: list[str]) -> None: ...

    def delete_document(self, doc_id: str) -> None: ...

    def keyword_search(self, query: str, k: int, filters: Filters | None = None) -> list[tuple[str, float]]: ...

    def vector_search(self, vec: np.ndarray, k: int, filters: Filters | None = None) -> list[tuple[str, float]]: ...

    def get_chunks(self, chunk_ids: list[str]) -> dict[str, tuple[Chunk, Document]]:
        """chunk_id -> (chunk, its document *without* text loaded) for result assembly."""
        ...

    def save_graph(self, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None: ...

    def load_graph(self, name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]: ...

    def stats(self) -> dict[str, Any]: ...

    def close(self) -> None: ...
