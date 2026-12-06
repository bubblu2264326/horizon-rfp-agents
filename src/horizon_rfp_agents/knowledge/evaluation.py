"""Retrieval evaluation: recall@k, MRR and quote-hit@k on ``data/knowledge/retrieval_eval.yaml``.

* **recall@k (doc)** - a top-k chunk comes from a source document that an expected item cites.
* **quote-hit@k** - stricter: a top-k chunk contains the verbatim quote of an expected item.
* **item-recall@k** - an expected evidence id is among the top-k items of ``evidence_items`` (what the
  Research agent actually receives).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .retrieval import HybridRetriever
from .settings import KBSettings

KS = (1, 3, 5, 10)


def load_eval(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or KBSettings().methods_dir / "retrieval_eval.yaml"
    return yaml.safe_load(Path(p).read_text())["cases"]


def run_eval(
    retriever: HybridRetriever,
    cases: list[dict[str, Any]],
    mode: str = "hybrid",
    rerank: bool | None = False,
    ks: tuple[int, ...] = KS,
) -> dict[str, Any]:
    kmax = max(ks)
    rows = []
    for c in cases:
        exp = set(c["expected"])
        hits = retriever.search(c["query"], k=kmax, mode=mode, rerank=rerank)
        doc_rank = next((i for i, h in enumerate(hits, 1) if exp & set(h.evidence_ids)), None)
        quote_rank = next((i for i, h in enumerate(hits, 1) if exp & {s.evidence_id for s in h.quote_spans}), None)
        items = retriever.evidence_items(c["query"], k_items=5) if mode == "hybrid" and not rerank else []
        item_rank = next((i for i, it in enumerate(items, 1) if it.evidence_id in exp), None)
        rows.append(
            {
                "id": c["id"],
                "lang": c.get("lang", "en"),
                "query": c["query"],
                "expected": sorted(exp),
                "doc_rank": doc_rank,
                "quote_rank": quote_rank,
                "item_rank": item_rank,
                "top": [h.evidence_ids[:3] for h in hits[:3]],
            }
        )
    return {"mode": mode, "rerank": bool(rerank), **summarise(rows, ks), "per_query": rows}


def summarise(rows: list[dict[str, Any]], ks: tuple[int, ...] = KS) -> dict[str, Any]:
    def block(rs: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rs) or 1
        out = {f"recall@{k}": round(sum(1 for r in rs if r["doc_rank"] and r["doc_rank"] <= k) / n, 3) for k in ks}
        out["mrr"] = round(sum(1 / r["doc_rank"] for r in rs if r["doc_rank"]) / n, 3)
        out["quote_hit@5"] = round(sum(1 for r in rs if r["quote_rank"] and r["quote_rank"] <= 5) / n, 3)
        if any(r["item_rank"] is not None for r in rs):
            out["item_recall@5"] = round(sum(1 for r in rs if r["item_rank"]) / n, 3)
        out["n"] = len(rs)
        return out

    res = {"all": block(rows)}
    for lang in sorted({r["lang"] for r in rows}):
        res[lang] = block([r for r in rows if r["lang"] == lang])
    return res
