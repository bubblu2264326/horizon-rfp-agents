"""Production backend: Postgres + pgvector.

* Vectors in a ``vector(dim)`` column with an HNSW index (``vector_cosine_ops``) - pgvector's recommended
  index for a speed/recall trade-off without a training step.
* Keyword leg: a generated ``tsvector`` column with a GIN index, ranked with ``ts_rank_cd`` (cover density;
  Postgres has no native BM25, so scores differ from the SQLite leg - only *ranks* are fused, via RRF).
* Filters are plain SQL predicates on document columns (text[] for topics / evidence ids). With pgvector
  >= 0.8 we enable ``hnsw.iterative_scan`` so filtered ANN queries still return k rows.
* Knowledge graph: ``kg_nodes`` / ``kg_edges`` property-graph tables with JSONB properties.

Connection: ``DATABASE_URL``. Requires ``CREATE EXTENSION vector`` permission (or the extension pre-installed).
"""

from __future__ import annotations

import contextlib
import json
import threading
from typing import Any

import numpy as np

from ..models import Chunk, DocMeta, Document, Filters
from .base import query_terms

TS_CONFIG = "english"


def _schema(dim: int) -> str:
    return f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS kb_documents (
    doc_id TEXT PRIMARY KEY, collection TEXT NOT NULL, source_keys TEXT[] NOT NULL, meta JSONB NOT NULL,
    title TEXT, publisher TEXT, year INTEGER, geography TEXT, source_type TEXT, reliability TEXT,
    topics TEXT[], evidence_ids TEXT[], index_hash TEXT NOT NULL, text TEXT NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS kb_documents_topics ON kb_documents USING gin (topics);
CREATE INDEX IF NOT EXISTS kb_documents_evidence ON kb_documents USING gin (evidence_ids);
CREATE TABLE IF NOT EXISTS kb_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
    seq INTEGER, start_pos INTEGER, end_pos INTEGER, section TEXT, text TEXT, header TEXT,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('{TS_CONFIG}', coalesce(header, '') || ' ' || text)) STORED,
    embedding vector({dim})
);
CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks (doc_id);
CREATE INDEX IF NOT EXISTS kb_chunks_tsv ON kb_chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS kb_chunks_hnsw ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE TABLE IF NOT EXISTS kg_nodes (
    graph TEXT, id TEXT, type TEXT, label TEXT, props JSONB, PRIMARY KEY (graph, id)
);
CREATE TABLE IF NOT EXISTS kg_edges (
    graph TEXT, src TEXT, dst TEXT, type TEXT, props JSONB, PRIMARY KEY (graph, src, dst, type)
);
CREATE INDEX IF NOT EXISTS kg_edges_dst ON kg_edges (graph, dst);
"""


def _filter_sql(f: Filters | None) -> tuple[str, list[Any]]:
    if f is None or f.is_empty():
        return "", []
    w: list[str] = []
    p: list[Any] = []
    if f.geography:
        w.append("d.geography ILIKE %s")
        p.append(f"%{f.geography}%")
    rel = f.reliability_set()
    if rel is not None:
        w.append("d.reliability = ANY(%s)")
        p.append(sorted(rel))
    if f.source_type:
        w.append("d.source_type = ANY(%s)")
        p.append(list(f.source_type))
    if f.year_min is not None:
        w.append("d.year >= %s")
        p.append(f.year_min)
    if f.year_max is not None:
        w.append("d.year <= %s")
        p.append(f.year_max)
    if f.collection:
        w.append("d.collection = ANY(%s)")
        p.append(list(f.collection))
    if f.topics:
        w.append("d.topics && %s::text[]")
        p.append(list(f.topics))
    if f.evidence_ids:
        w.append("d.evidence_ids && %s::text[]")
        p.append(list(f.evidence_ids))
    return " AND ".join(w), p


class PostgresStore:
    def __init__(self, url: str, dim: int | None = None):
        import psycopg

        self.url = url
        self._conn = psycopg.connect(url, autocommit=True)
        self._lock = threading.RLock()
        self._dim = dim
        self._registered = False
        self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        self._conn.execute("CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT)")
        self._register()
        old = self._meta("embed_dim")
        if old:
            self._init_schema(int(old))

    def _register(self) -> None:
        from pgvector.psycopg import register_vector

        register_vector(self._conn)
        self._registered = True

    def _meta(self, key: str) -> str | None:
        r = self._conn.execute("SELECT value FROM kb_meta WHERE key=%s", (key,)).fetchone()
        return r[0] if r else None

    def _init_schema(self, dim: int) -> None:
        with self._lock:
            for stmt in _schema(dim).split(";"):
                if stmt.strip():
                    self._conn.execute(stmt)
            self._dim = dim
            # pgvector >= 0.8: keep returning k rows when WHERE filters remove ANN candidates
            with contextlib.suppress(Exception):
                self._conn.execute("SET hnsw.iterative_scan = relaxed_order")
            self._conn.execute("SET hnsw.ef_search = 100")

    def ensure_model(self, model: str, dim: int) -> bool:
        with self._lock:
            old_model, old_dim = self._meta("embed_model"), self._meta("embed_dim")
            reset = old_model is not None and (old_model != model or int(old_dim or 0) != dim)
            if reset:
                self._conn.execute("DROP TABLE IF EXISTS kb_chunks")
                self._conn.execute("DELETE FROM kb_documents") if self._table_exists("kb_documents") else None
            self._init_schema(dim)
            for k, v in (("embed_model", model), ("embed_dim", str(dim))):
                self._conn.execute(
                    "INSERT INTO kb_meta VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (k, v)
                )
            return reset

    def _table_exists(self, name: str) -> bool:
        return bool(self._conn.execute("SELECT to_regclass(%s)", (name,)).fetchone()[0])

    # ------------------------------------------------------------------ documents
    def documents(self, collection: str | None = None) -> dict[str, dict[str, Any]]:
        if not self._table_exists("kb_documents"):
            return {}
        q = "SELECT doc_id, index_hash, source_keys, collection FROM kb_documents"
        rows = self._conn.execute(
            q + (" WHERE collection=%s" if collection else ""), (collection,) if collection else ()
        )
        return {r[0]: {"index_hash": r[1], "source_keys": list(r[2]), "collection": r[3]} for r in rows.fetchall()}

    def get_document(self, doc_id: str) -> Document | None:
        r = self._conn.execute(
            "SELECT doc_id, collection, source_keys, meta, index_hash, text FROM kb_documents WHERE doc_id=%s",
            (doc_id,),
        ).fetchone()
        if not r:
            return None
        return Document(
            doc_id=r[0],
            collection=r[1],
            source_keys=list(r[2]),
            meta=DocMeta.model_validate(r[3]),
            index_hash=r[4],
            text=r[5],
        )

    def upsert_document(self, doc: Document, chunks: list[Chunk], vectors: np.ndarray) -> None:
        m = doc.meta
        with self._lock, self._conn.transaction():
            self._conn.execute("DELETE FROM kb_documents WHERE doc_id=%s", (doc.doc_id,))
            self._conn.execute(
                "INSERT INTO kb_documents (doc_id, collection, source_keys, meta, title, publisher, year, geography,"
                " source_type, reliability, topics, evidence_ids, index_hash, text)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    doc.doc_id,
                    doc.collection,
                    doc.source_keys,
                    json.dumps(m.model_dump()),
                    m.title,
                    m.publisher,
                    m.year,
                    m.geography,
                    m.source_type,
                    m.reliability.upper(),
                    m.topics,
                    m.evidence_ids,
                    doc.index_hash,
                    doc.text,
                ),
            )
            with self._conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO kb_chunks (chunk_id, doc_id, seq, start_pos, end_pos, section, text, header,"
                    " embedding) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [
                        (
                            c.chunk_id,
                            c.doc_id,
                            c.seq,
                            c.start,
                            c.end,
                            c.section,
                            c.text,
                            c.header,
                            np.asarray(v, np.float32),
                        )
                        for c, v in zip(chunks, vectors, strict=True)
                    ],
                )

    def set_source_keys(self, doc_id: str, source_keys: list[str]) -> None:
        self._conn.execute("UPDATE kb_documents SET source_keys=%s WHERE doc_id=%s", (source_keys, doc_id))

    def delete_document(self, doc_id: str) -> None:
        self._conn.execute("DELETE FROM kb_documents WHERE doc_id=%s", (doc_id,))

    # ------------------------------------------------------------------ search
    def keyword_search(self, query: str, k: int, filters: Filters | None = None) -> list[tuple[str, float]]:
        terms = query_terms(query)
        if not terms:
            return []
        tsq = " | ".join(terms)  # \w-only tokens: safe in to_tsquery syntax
        where, params = _filter_sql(filters)
        sql = (
            f"SELECT c.chunk_id, ts_rank_cd(c.tsv, q) AS s FROM kb_chunks c JOIN kb_documents d USING (doc_id),"
            f" to_tsquery('{TS_CONFIG}', %s) q WHERE c.tsv @@ q"
            + (f" AND {where}" if where else "")
            + " ORDER BY s DESC LIMIT %s"
        )
        with self._lock:
            rows = self._conn.execute(sql, [tsq, *params, k]).fetchall()
        return [(r[0], float(r[1])) for r in rows]

    def vector_search(self, vec: np.ndarray, k: int, filters: Filters | None = None) -> list[tuple[str, float]]:
        where, params = _filter_sql(filters)
        v = np.asarray(vec, np.float32)
        sql = (
            "SELECT c.chunk_id, 1 - (c.embedding <=> %s) AS s FROM kb_chunks c JOIN kb_documents d USING (doc_id)"
            + (f" WHERE {where}" if where else "")
            + " ORDER BY c.embedding <=> %s LIMIT %s"
        )
        with self._lock:
            rows = self._conn.execute(sql, [v, *params, v, k]).fetchall()
        return [(r[0], float(r[1])) for r in rows]

    def get_chunks(self, chunk_ids: list[str]) -> dict[str, tuple[Chunk, Document]]:
        if not chunk_ids:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.chunk_id, c.doc_id, c.seq, c.start_pos, c.end_pos, c.section, c.text, c.header,"
                " d.collection, d.source_keys, d.meta, d.index_hash FROM kb_chunks c JOIN kb_documents d"
                " USING (doc_id) WHERE c.chunk_id = ANY(%s)",
                (list(chunk_ids),),
            ).fetchall()
        out = {}
        for r in rows:
            ch = Chunk(chunk_id=r[0], doc_id=r[1], seq=r[2], start=r[3], end=r[4], section=r[5], text=r[6], header=r[7])
            doc = Document(
                doc_id=r[1],
                collection=r[8],
                source_keys=list(r[9]),
                meta=DocMeta.model_validate(r[10]),
                index_hash=r[11],
                text="",
            )
            out[r[0]] = (ch, doc)
        return out

    # ------------------------------------------------------------------ graph
    def _graph_tables(self) -> None:
        if not self._table_exists("kg_nodes"):
            self._init_schema(self._dim or 384)

    def save_graph(self, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None:
        self._graph_tables()
        with self._lock, self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute("DELETE FROM kg_nodes WHERE graph=%s", (name,))
            cur.execute("DELETE FROM kg_edges WHERE graph=%s", (name,))
            cur.executemany(
                "INSERT INTO kg_nodes VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                [(name, n["id"], n["type"], n.get("label", ""), json.dumps(n.get("props", {}))) for n in nodes],
            )
            cur.executemany(
                "INSERT INTO kg_edges VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                [(name, e["source"], e["target"], e["type"], json.dumps(e.get("props", {}))) for e in edges],
            )

    def load_graph(self, name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        self._graph_tables()
        nodes = [
            {"id": r[0], "type": r[1], "label": r[2], "props": r[3] or {}}
            for r in self._conn.execute("SELECT id, type, label, props FROM kg_nodes WHERE graph=%s", (name,))
        ]
        edges = [
            {"source": r[0], "target": r[1], "type": r[2], "props": r[3] or {}}
            for r in self._conn.execute("SELECT src, dst, type, props FROM kg_edges WHERE graph=%s", (name,))
        ]
        return nodes, edges

    def stats(self) -> dict[str, Any]:
        docs = (
            dict(self._conn.execute("SELECT collection, COUNT(*) FROM kb_documents GROUP BY collection").fetchall())
            if self._table_exists("kb_documents")
            else {}
        )
        n = self._conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0] if self._table_exists("kb_chunks") else 0
        return {
            "backend": "postgres",
            "documents": docs,
            "chunks": n,
            "embed_model": self._meta("embed_model"),
            "embed_dim": int(self._meta("embed_dim") or 0),
        }

    def close(self) -> None:
        self._conn.close()
