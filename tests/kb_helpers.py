"""Shared builders for knowledge-layer tests (offline: deterministic hash embedder, temp SQLite)."""

from __future__ import annotations

from pathlib import Path

from horizon_rfp_agents.config import DATA
from horizon_rfp_agents.knowledge import Knowledge
from horizon_rfp_agents.knowledge.embeddings import HashEmbedder
from horizon_rfp_agents.knowledge.settings import KBSettings
from horizon_rfp_agents.knowledge.stores.sqlite import SQLiteStore

EVIDENCE_YAML = DATA / "evidence" / "evidence.yaml"


def make_kb(tmp: Path, evidence_yaml: Path = EVIDENCE_YAML, ingest: bool = True) -> Knowledge:
    s = KBSettings()
    s.kb_dir = tmp
    s.embed_model = "hash-512"
    s.rerank = False
    kb = Knowledge(
        settings=s, store=SQLiteStore(tmp / "kb.sqlite"), embedder=HashEmbedder(512), evidence_yaml=evidence_yaml
    )
    if ingest:
        kb.ingest(evidence=True)
    return kb
