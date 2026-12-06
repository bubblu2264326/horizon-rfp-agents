"""The ``Knowledge`` facade: one object that agents, the CLI and the API use.

kb = Knowledge()                      # backend, model, paths from KBSettings (env)
kb.ingest()                           # evidence pack (incremental) [+ files]
kb.search("why do shelves go empty", k=5, geography="UK", min_reliability="B")
kb.evidence_for("supplier on-time delivery definition")
kb.graph(run_dir).impact_of("C-01")
kb.methods(applies_to="kpi", check="code")
kb.sql("SELECT store, SUM(waste) FROM waste GROUP BY 1")
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import yaml

from ..config import DATA
from .embeddings import Embedder, Reranker, make_embedder
from .ingest import Ingestor, IngestReport
from .kg import KnowledgeGraph, build_graph
from .methods import Case, Library, Method, Rule, load_library
from .models import DocMeta, Filters, SearchHit
from .retrieval import EvidenceHit, HybridRetriever
from .settings import KBSettings
from .stores import KBStore, open_store
from .tabular import QueryResult, TabularStore

log = logging.getLogger(__name__)
EVIDENCE_YAML = DATA / "evidence" / "evidence.yaml"


class Knowledge:
    def __init__(
        self,
        settings: KBSettings | None = None,
        store: KBStore | None = None,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        evidence_yaml: Path = EVIDENCE_YAML,
    ):
        self.s = settings or KBSettings()
        self._store, self._embedder, self._reranker = store, embedder, reranker
        self.evidence_yaml = Path(evidence_yaml)
        self._lock = threading.RLock()
        self._retriever: HybridRetriever | None = None
        self._tabular: TabularStore | None = None
        self._checked = False

    # ------------------------------------------------------------------ components (lazy)
    @property
    def store(self) -> KBStore:
        with self._lock:
            if self._store is None:
                self._store = open_store(self.s)
            return self._store

    @property
    def embedder(self) -> Embedder:
        with self._lock:
            if self._embedder is None:
                self._embedder = make_embedder(self.s.embed_model, cache_dir=str(self.s.model_cache))
            return self._embedder

    @property
    def reranker(self) -> Reranker | None:
        with self._lock:
            if self._reranker is None and self.s.rerank:
                self._reranker = Reranker(self.s.rerank_model, cache_dir=str(self.s.model_cache))
            return self._reranker

    @property
    def tabular(self) -> TabularStore:
        if self._tabular is None:
            self._tabular = TabularStore(self.s.duckdb_path)
        return self._tabular

    def _quotes(self) -> dict[str, str]:
        if not self.evidence_yaml.exists():
            return {}
        raw = yaml.safe_load(self.evidence_yaml.read_text()) or []
        return {str(e["id"]): str(e.get("quote") or "") for e in raw if isinstance(e, dict) and e.get("id")}

    @property
    def retriever(self) -> HybridRetriever:
        with self._lock:
            if self._retriever is None:
                self._retriever = HybridRetriever(self.store, self.embedder, self.reranker, quotes=self._quotes())
            return self._retriever

    # ------------------------------------------------------------------ ingestion
    def ingest(
        self,
        evidence: bool = True,
        paths: list[Path] | None = None,
        collection: str = "client",
        defaults: DocMeta | None = None,
        context_writer=None,
    ) -> list[IngestReport]:
        ing = Ingestor(self.store, self.embedder, context_writer=context_writer)
        reports = []
        if evidence and self.evidence_yaml.exists():
            reports.append(ing.ingest_evidence_pack(self.evidence_yaml, prune=True))
        if paths:
            reports.append(ing.ingest_paths(list(paths), collection=collection, defaults=defaults))
            for p in paths:  # tabular files also go to the SQL store
                for f in [p] if Path(p).is_file() else sorted(Path(p).rglob("*")):
                    if f.suffix.lower() in {".csv", ".tsv", ".xlsx", ".xlsm"}:
                        self.tabular.load(f)
        with self._lock:
            self._retriever = None  # quotes / matrix caches refresh on next use
            self._checked = True
        return reports

    def ensure_index(self) -> None:
        """Incrementally (re)index the evidence pack once per process; cheap when nothing changed."""
        with self._lock:
            if self._checked:
                return
            self.ingest(evidence=True)

    # ------------------------------------------------------------------ retrieval
    def search(
        self,
        query: str,
        k: int = 8,
        filters: Filters | None = None,
        mode: str = "hybrid",
        rerank: bool | None = None,
        **filter_kwargs: Any,
    ) -> list[SearchHit]:
        """Hybrid search. Filters as a ``Filters`` object or keywords: geography, min_reliability,
        reliability, source_type, year_min, year_max, topics, collection, evidence_ids."""
        self.ensure_index()
        f = filters or (Filters(**filter_kwargs) if filter_kwargs else None)
        return self.retriever.search(query, k=k, filters=f, mode=mode, rerank=rerank)

    def evidence_for(
        self, query: str, k: int = 10, filters: Filters | None = None, **filter_kwargs: Any
    ) -> list[EvidenceHit]:
        self.ensure_index()
        f = filters or (Filters(**filter_kwargs) if filter_kwargs else None)
        return self.retriever.evidence_items(query, k_items=k, filters=f)

    # ------------------------------------------------------------------ graph
    def graph(self, run_dir: Path | None = None, persist: str | None = "default") -> KnowledgeGraph:
        """Build the knowledge graph (data + optional run) and persist it under ``persist`` in the store."""
        doc_of = self._doc_of()
        tables = None
        if self.s.duckdb_path.exists():
            try:
                tables = self.tabular.schema(sample_rows=0)
            except Exception as e:  # graph must not fail because client data is unreadable
                log.warning("client tables not added to graph: %s", e)
        kg = build_graph(run_dir=run_dir, doc_of=doc_of, tables=tables)
        if persist:
            self.store.save_graph(persist, *kg.records())
        return kg

    def load_graph(self, name: str = "default") -> KnowledgeGraph:
        return KnowledgeGraph.from_records(*self.store.load_graph(name))

    def _doc_of(self) -> dict[str, tuple[str, str]] | None:
        try:
            docs = self.store.documents("evidence")
        except Exception:
            return None
        out: dict[str, tuple[str, str]] = {}
        for did, info in docs.items():
            title = ""
            for key in info["source_keys"]:
                if key.startswith("evidence:"):
                    if not title:
                        d = self.store.get_document(did)
                        title = d.meta.title if d else did
                    out[key.split(":", 1)[1]] = (did, title)
        return out or None

    # ------------------------------------------------------------------ methods & cases
    @property
    def library(self) -> Library:
        return load_library(self.s.methods_dir)

    def methods(self, query: str | None = None, category: str | None = None) -> list[Method]:
        return self.library.find_methods(query, category)

    def rules(self, **kw: Any) -> list[Rule]:
        return self.library.find_rules(**kw)

    def cases(self, **kw: Any) -> list[Case]:
        return self.library.find_cases(**kw)

    # ------------------------------------------------------------------ structured data
    def load_table(self, file: Path, table: str | None = None) -> list[str]:
        return self.tabular.load(Path(file), table)

    def tables(self) -> dict[str, dict[str, Any]]:
        return self.tabular.schema()

    def sql(self, query: str, params: list[Any] | None = None, max_rows: int = 1000) -> QueryResult:
        return self.tabular.query(query, params=params, max_rows=max_rows)

    def stats(self) -> dict[str, Any]:
        return self.store.stats()


_DEFAULT: Knowledge | None = None
_DEFAULT_LOCK = threading.Lock()


def get_knowledge() -> Knowledge:
    """Process-wide default instance (configured from the environment)."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = Knowledge()
        return _DEFAULT


def set_knowledge(kb: Knowledge | None) -> None:
    """Swap the default instance (tests, or an app wiring its own backend)."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        _DEFAULT = kb
