"""HTTP routes for the knowledge layer (mounted by ``horizon_rfp_agents.api`` under ``/api/kb``).

GET /api/kb/search?q=...&k=8&geography=&min_reliability=&source_type=&topic=&year_min=&year_max=&mode=
GET /api/kb/evidence?q=...&k=10          evidence items ranked for a question
GET /api/kb/graph?run=latest             knowledge graph JSON {nodes, edges, node_types, edge_types, stats}
GET /api/kb/graph/impact?node=C-01       what depends on a node
GET /api/kb/graph/evidence?node=L1       evidence behind a node
GET /api/kb/methods?category=&applies_to=&check=   methods, rules and cases
GET /api/kb/stats                        index statistics
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

LIST_PARAM = Query(None)

router = APIRouter(prefix="/api/kb", tags=["knowledge"])


def _kb():
    from . import get_knowledge

    return get_knowledge()


@router.get("/search")
def search(
    q: str = Query(..., min_length=2, max_length=500),
    k: int = Query(8, ge=1, le=50),
    geography: str | None = None,
    min_reliability: Literal["A", "B", "C", "D"] | None = None,
    source_type: list[str] | None = LIST_PARAM,
    topic: list[str] | None = LIST_PARAM,
    year_min: int | None = None,
    year_max: int | None = None,
    collection: list[str] | None = LIST_PARAM,
    mode: Literal["hybrid", "bm25", "dense"] = "hybrid",
) -> dict[str, Any]:
    from .models import Filters

    f = Filters(
        geography=geography,
        min_reliability=min_reliability,
        source_type=source_type,
        topics=topic,
        year_min=year_min,
        year_max=year_max,
        collection=collection,
    )
    hits = _kb().search(q, k=k, filters=f, mode=mode)
    return {"query": q, "filters": f.model_dump(exclude_none=True), "hits": [h.to_public() for h in hits]}


@router.get("/evidence")
def evidence(q: str = Query(..., min_length=2, max_length=500), k: int = Query(10, ge=1, le=50)) -> dict[str, Any]:
    items = _kb().evidence_for(q, k=k)
    return {
        "query": q,
        "items": [
            {"evidence_id": i.evidence_id, "rank": i.rank, "quote_in_chunk": i.quote_in_chunk, "hit": i.hit.to_public()}
            for i in items
        ],
    }


def _graph(run: str | None):
    from .cli import _run_dir

    return _kb().graph(_run_dir(run) if run else None)


@router.get("/graph")
def graph(run: str | None = "latest") -> dict[str, Any]:
    return _graph(run).to_json()


@router.get("/graph/impact")
def graph_impact(node: str, run: str | None = "latest") -> dict[str, Any]:
    try:
        return _graph(run).impact_of(node)
    except KeyError as e:
        raise HTTPException(404, f"unknown node {node}") from e


@router.get("/graph/evidence")
def graph_evidence(node: str, run: str | None = "latest") -> dict[str, Any]:
    try:
        return {"node": node, "evidence": _graph(run).evidence_for(node)}
    except KeyError as e:
        raise HTTPException(404, f"unknown node {node}") from e


@router.get("/methods")
def methods(
    category: str | None = None,
    q: str | None = None,
    applies_to: str | None = None,
    check: Literal["code", "llm", "human"] | None = None,
) -> dict[str, Any]:
    kb = _kb()
    return {
        "methods": [m.model_dump() for m in kb.methods(q, category)],
        "rules": [r.model_dump() for r in kb.rules(query=q, applies_to=applies_to, check=check)]
        if (applies_to or check)
        else None,
        "cases": [c.model_dump() for c in kb.cases()],
    }


@router.get("/stats")
def stats() -> dict[str, Any]:
    return _kb().stats()
