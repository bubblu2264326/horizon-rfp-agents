"""Hybrid retrieval: BM25 (keyword) + dense vectors, fused with Reciprocal Rank Fusion, optional rerank.

RRF (Cormack, Clarke & Buettcher, SIGIR 2009) scores a chunk by sum(1 / (k + rank)) over the retrievers
that returned it; it needs no score normalisation, which matters because BM25, ts_rank_cd and cosine
similarities live on different scales. k = 60 is the paper's constant and the common default.
"""

from __future__ import annotations

from dataclasses import dataclass

from .chunking import find_normalized
from .embeddings import Embedder, Reranker
from .models import Filters, QuoteSpan, SearchHit
from .stores import KBStore

RRF_K = 60


def rrf(rankings: dict[str, list[str]], k: int = RRF_K) -> list[tuple[str, float, dict[str, int | None]]]:
    """Fuse named ranked lists of ids. Returns (id, score, {retriever: rank or None}) best first."""
    scores: dict[str, float] = {}
    ranks: dict[str, dict[str, int | None]] = {}
    for name, ids in rankings.items():
        for r, cid in enumerate(ids, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + r)
            ranks.setdefault(cid, dict.fromkeys(rankings))[name] = r
    order = sorted(scores, key=lambda c: (-scores[c], c))
    return [(c, scores[c], ranks[c]) for c in order]


@dataclass
class EvidenceHit:
    evidence_id: str
    hit: SearchHit
    rank: int
    quote_in_chunk: bool


class HybridRetriever:
    def __init__(
        self,
        store: KBStore,
        embedder: Embedder,
        reranker: Reranker | None = None,
        quotes: dict[str, str] | None = None,
        candidates: int = 50,
        rerank_top: int = 30,
    ):
        self.store, self.embedder, self.reranker = store, embedder, reranker
        self.quotes = quotes or {}  # evidence id -> verbatim quote, used to mark quote spans in hits
        self.candidates, self.rerank_top = candidates, rerank_top

    def search(
        self,
        query: str,
        k: int = 8,
        filters: Filters | None = None,
        mode: str = "hybrid",
        rerank: bool | None = None,
    ) -> list[SearchHit]:
        """Top-k chunks with provenance. mode: hybrid | bm25 | dense."""
        if not query.strip():
            return []
        lists: dict[str, list[str]] = {}
        if mode in {"hybrid", "bm25"}:
            lists["bm25"] = [c for c, _ in self.store.keyword_search(query, self.candidates, filters)]
        if mode in {"hybrid", "dense"}:
            qv = self.embedder.embed_query(query)
            lists["dense"] = [c for c, _ in self.store.vector_search(qv, self.candidates, filters)]
        fused = rrf(lists)
        use_rerank = self.reranker is not None and (rerank if rerank is not None else True)
        pool = fused[: max(k, self.rerank_top)] if use_rerank else fused[:k]
        rows = self.store.get_chunks([c for c, _, _ in pool])
        hits: list[SearchHit] = []
        for cid, score, ranks in pool:
            if cid not in rows:
                continue
            ch, doc = rows[cid]
            hits.append(
                SearchHit(
                    chunk_id=cid,
                    doc_id=ch.doc_id,
                    text=ch.text,
                    start=ch.start,
                    end=ch.end,
                    section=ch.section,
                    collection=doc.collection,
                    meta=doc.meta,
                    score=score,
                    ranks=ranks,
                    quote_spans=self._spans(ch.text, ch.start, doc.meta.evidence_ids),
                )
            )
        if use_rerank and hits:
            texts = [f"{h.meta.title}\n{h.text}" for h in hits]
            for i, (h, s) in enumerate(zip(hits, self.reranker.score(query, texts), strict=True), 1):
                h.ranks["rrf"] = i
                h.score = s
            hits.sort(key=lambda h: -h.score)
        return hits[:k]

    def _spans(self, text: str, offset: int, evidence_ids: list[str]) -> list[QuoteSpan]:
        spans = []
        for eid in evidence_ids:
            q = self.quotes.get(eid)
            if not q:
                continue
            loc = find_normalized(text, q)
            if loc:
                spans.append(QuoteSpan(evidence_id=eid, start=offset + loc[0], end=offset + loc[1]))
        return spans

    def evidence_items(
        self, query: str, k_items: int = 10, filters: Filters | None = None, k_chunks: int = 40
    ) -> list[EvidenceHit]:
        """Aggregate chunk hits to evidence items (an item ranks at its best chunk).

        A chunk of a shared source is attributed first to the items whose quote it contains, then to the
        other items citing the same source.
        """
        out: list[EvidenceHit] = []
        seen: set[str] = set()
        for h in self.search(query, k=k_chunks, filters=filters):
            quoted = [s.evidence_id for s in h.quote_spans]
            for eid in quoted + [e for e in h.meta.evidence_ids if e not in quoted]:
                if eid in seen:
                    continue
                if filters and filters.evidence_ids and eid not in filters.evidence_ids:
                    continue
                seen.add(eid)
                out.append(EvidenceHit(eid, h, len(out) + 1, eid in quoted))
                if len(out) >= k_items:
                    return out
        return out
