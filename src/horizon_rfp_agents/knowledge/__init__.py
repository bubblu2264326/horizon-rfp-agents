"""Knowledge layer: hybrid-search knowledge base, knowledge graph, method library and SQL over client data.

Agent-facing API (module-level functions use the process-wide default ``Knowledge``)::

    from horizon_rfp_agents import knowledge
    knowledge.search("stockout root causes", k=5, min_reliability="B")   # -> list[SearchHit]
    knowledge.evidence_for("supplier OTIF definition")                    # -> list[EvidenceHit]
    knowledge.graph().impact_of("C-01")                                   # -> KnowledgeGraph queries
    knowledge.methods(category="storyline"); knowledge.rules(applies_to="kpi", check="code")
    knowledge.sql("SELECT ...", params=[...])                             # read-only, guarded

See docs/knowledge.md. Heavy dependencies (ONNX models, DuckDB, NetworkX) load lazily.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .kb import Knowledge, get_knowledge, set_knowledge
from .models import DocMeta, Filters, SearchHit
from .settings import KBSettings, retrieval_enabled

__all__ = [
    "DocMeta",
    "Filters",
    "KBSettings",
    "Knowledge",
    "SearchHit",
    "cases",
    "evidence_for",
    "get_knowledge",
    "graph",
    "methods",
    "retrieval_enabled",
    "rules",
    "search",
    "set_knowledge",
    "sql",
]


def search(query: str, k: int = 8, **kw: Any):
    return get_knowledge().search(query, k=k, **kw)


def evidence_for(query: str, k: int = 10, **kw: Any):
    return get_knowledge().evidence_for(query, k=k, **kw)


def graph(run_dir: Path | None = None, persist: str | None = "default"):
    return get_knowledge().graph(run_dir, persist=persist)


def methods(query: str | None = None, category: str | None = None):
    return get_knowledge().methods(query, category)


def rules(**kw: Any):
    return get_knowledge().rules(**kw)


def cases(**kw: Any):
    return get_knowledge().cases(**kw)


def sql(query: str, params: list[Any] | None = None, max_rows: int = 1000):
    return get_knowledge().sql(query, params=params, max_rows=max_rows)
