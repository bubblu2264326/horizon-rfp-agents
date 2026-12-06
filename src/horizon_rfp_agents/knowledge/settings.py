"""Knowledge-layer configuration. Everything is an environment variable so deployments switch backends
without code changes.

    HORIZON_KB_BACKEND      sqlite (default, embedded, dev) | postgres (production, needs DATABASE_URL)
    DATABASE_URL            postgresql://... (pgvector extension must be installable)
    HORIZON_KB_DIR          where the embedded index, DuckDB file and model cache live (default .cache/kb)
    HORIZON_EMBED_MODEL     local ONNX embedding model (default intfloat/multilingual-e5-small); "hash" = offline
    HORIZON_RERANK          off (default) | on  -> local cross-encoder over the fused top candidates
    HORIZON_RERANK_MODEL    default Xenova/ms-marco-MiniLM-L-6-v2
    HORIZON_RETRIEVAL       off (default) | on  -> Research agent gets top-k evidence instead of the whole pack
    HORIZON_KB_LLM_CONTEXT  off (default) | on  -> add an LLM-written context sentence to each chunk header

Embeddings always run locally on CPU: no text leaves the machine (GCC data-residency requirement).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from ..config import CACHE_DIR, DATA


def _flag(name: str, default: str = "off") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "on", "true", "yes"}


@dataclass
class KBSettings:
    backend: str = field(default_factory=lambda: os.getenv("HORIZON_KB_BACKEND", "sqlite").strip().lower())
    database_url: str | None = field(default_factory=lambda: os.getenv("DATABASE_URL") or None)
    kb_dir: Path = field(default_factory=lambda: Path(os.getenv("HORIZON_KB_DIR", str(CACHE_DIR / "kb"))))
    embed_model: str = field(default_factory=lambda: os.getenv("HORIZON_EMBED_MODEL", "intfloat/multilingual-e5-small"))
    rerank: bool = field(default_factory=lambda: _flag("HORIZON_RERANK"))
    rerank_model: str = field(
        default_factory=lambda: os.getenv("HORIZON_RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
    )
    llm_context: bool = field(default_factory=lambda: _flag("HORIZON_KB_LLM_CONTEXT"))
    methods_dir: Path = DATA / "knowledge"

    @property
    def model_cache(self) -> Path:
        return Path(os.getenv("FASTEMBED_CACHE_PATH", str(CACHE_DIR / "fastembed")))

    @property
    def sqlite_path(self) -> Path:
        return self.kb_dir / "kb.sqlite"

    @property
    def duckdb_path(self) -> Path:
        return self.kb_dir / "tables.duckdb"


def retrieval_enabled() -> bool:
    """Research-agent integration switch. Off by default so recorded LLM cache keys stay valid."""
    return _flag("HORIZON_RETRIEVAL")
