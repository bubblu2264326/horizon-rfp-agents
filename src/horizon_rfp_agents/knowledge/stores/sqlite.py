"""Embedded backend: one SQLite file. FTS5 gives real Okapi BM25 (``bm25()``); vectors are float32 BLOBs
searched exactly with numpy (brute force is faster than any ANN index below ~100k chunks and has
perfect recall). No server, no extension, works on any laptop.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import numpy as np

from ..models import Chunk, DocMeta, Document, Filters
from .base import query_terms

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS kb_documents (
    doc_id TEXT PRIMARY KEY, collection TEXT NOT NULL, source_keys TEXT NOT NULL, meta TEXT NOT NULL,
    title TEXT, publisher TEXT, year INTEGER, geography TEXT, source_type TEXT, reliability TEXT,
    topics TEXT, evidence_ids TEXT, index_hash TEXT NOT NULL, text TEXT NOT NULL,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS kb_chunks (
    rid INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE NOT NULL,
    doc_id TEXT NOT NULL REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
    seq INTEGER, start_pos INTEGER, end_pos INTEGER, section TEXT, text TEXT, header TEXT, embedding BLOB
);
CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(body, tokenize='porter unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS kg_nodes (graph TEXT, id TEXT, type TEXT, label TEXT, props TEXT, PRIMARY KEY (graph, id));
CREATE TABLE IF NOT EXISTS kg_edges (
    graph TEXT, src TEXT, dst TEXT, type TEXT, props TEXT, PRIMARY KEY (graph, src, dst, type)
);
"""


def _filter_sql(f: Filters | None, alias: str = "d") -> tuple[str, list[Any]]:
    if f is None or f.is_empty():
        return "", []
    w: list[str] = []
    p: list[Any] = []
    if f.geography:
        w.append(f"lower({alias}.geography) LIKE ?")
        p.append(f"%{f.geography.lower()}%")
    rel = f.reliability_set()
    if rel is not None:
        w.append(f"{alias}.reliability IN ({','.join('?' * len(rel)) or 'NULL'})")
        p += sorted(rel)
    if f.source_type:
        w.append(f"{alias}.source_type IN ({','.join('?' * len(f.source_type))})")
        p += f.source_type
    if f.year_min is not None:
        w.append(f"{alias}.year >= ?")
        p.append(f.year_min)
    if f.year_max is not None:
        w.append(f"{alias}.year <= ?")
        p.append(f.year_max)
    if f.collection:
        w.append(f"{alias}.collection IN ({','.join('?' * len(f.collection))})")
        p += f.collection
    for col, vals in (("topics", f.topics), ("evidence_ids", f.evidence_ids)):
        if vals:
            w.append(
                f"EXISTS (SELECT 1 FROM json_each({alias}.{col}) j WHERE j.value IN ({','.join('?' * len(vals))}))"
            )
            p += vals
    return " AND ".join(w), p


class SQLiteStore:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL") if self.path != ":memory:" else None
        self._db.executescript(SCHEMA)
        self._lock = threading.RLock()
        self._mat: tuple[np.ndarray, np.ndarray] | None = None  # (rids, matrix) cache for vector search

    # ------------------------------------------------------------------ meta
    def _meta(self, key: str) -> str | None:
        r = self._db.execute("SELECT value FROM kb_meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def ensure_model(self, model: str, dim: int) -> bool:
        with self._lock:
            old_model, old_dim = self._meta("embed_model"), self._meta("embed_dim")
            reset = old_model is not None and (old_model != model or int(old_dim or 0) != dim)
            if reset:
                self._db.execute("DELETE FROM kb_chunks")
                self._db.execute("DELETE FROM kb_fts")
                self._db.execute("DELETE FROM kb_documents")
                self._mat = None
            self._db.executemany(
                "INSERT OR REPLACE INTO kb_meta VALUES (?,?)", [("embed_model", model), ("embed_dim", str(dim))]
            )
            self._db.commit()
            return reset

    # ------------------------------------------------------------------ documents
    def documents(self, collection: str | None = None) -> dict[str, dict[str, Any]]:
        q = "SELECT doc_id, index_hash, source_keys, collection FROM kb_documents"
        rows = self._db.execute(q + (" WHERE collection=?" if collection else ""), (collection,) if collection else ())
        return {
            r[0]: {"index_hash": r[1], "source_keys": json.loads(r[2]), "collection": r[3]} for r in rows.fetchall()
        }

    def get_document(self, doc_id: str) -> Document | None:
        r = self._db.execute(
            "SELECT doc_id, collection, source_keys, meta, index_hash, text FROM kb_documents WHERE doc_id=?",
            (doc_id,),
        ).fetchone()
        if not r:
            return None
        return Document(
            doc_id=r[0],
            collection=r[1],
            source_keys=json.loads(r[2]),
            meta=DocMeta.model_validate_json(r[3]),
            index_hash=r[4],
            text=r[5],
        )

    def upsert_document(self, doc: Document, chunks: list[Chunk], vectors: np.ndarray) -> None:
        m = doc.meta
        with self._lock:
            self._delete(doc.doc_id)
            self._db.execute(
                "INSERT INTO kb_documents (doc_id, collection, source_keys, meta, title, publisher, year, geography,"
                " source_type, reliability, topics, evidence_ids, index_hash, text)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    doc.doc_id,
                    doc.collection,
                    json.dumps(doc.source_keys),
                    m.model_dump_json(),
                    m.title,
                    m.publisher,
                    m.year,
                    m.geography,
                    m.source_type,
                    m.reliability.upper(),
                    json.dumps(m.topics),
                    json.dumps(m.evidence_ids),
                    doc.index_hash,
                    doc.text,
                ),
            )
            for c, v in zip(chunks, vectors, strict=True):
                cur = self._db.execute(
                    "INSERT INTO kb_chunks (chunk_id, doc_id, seq, start_pos, end_pos, section, text, header,"
                    " embedding) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        c.chunk_id,
                        c.doc_id,
                        c.seq,
                        c.start,
                        c.end,
                        c.section,
                        c.text,
                        c.header,
                        np.asarray(v, np.float32).tobytes(),
                    ),
                )
                self._db.execute("INSERT INTO kb_fts (rowid, body) VALUES (?, ?)", (cur.lastrowid, c.indexed_text))
            self._db.commit()
            self._mat = None

    def set_source_keys(self, doc_id: str, source_keys: list[str]) -> None:
        with self._lock:
            self._db.execute("UPDATE kb_documents SET source_keys=? WHERE doc_id=?", (json.dumps(source_keys), doc_id))
            self._db.commit()

    def _delete(self, doc_id: str) -> None:
        self._db.execute("DELETE FROM kb_fts WHERE rowid IN (SELECT rid FROM kb_chunks WHERE doc_id=?)", (doc_id,))
        self._db.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))
        self._db.execute("DELETE FROM kb_documents WHERE doc_id=?", (doc_id,))

    def delete_document(self, doc_id: str) -> None:
        with self._lock:
            self._delete(doc_id)
            self._db.commit()
            self._mat = None

    # ------------------------------------------------------------------ search
    def keyword_search(self, query: str, k: int, filters: Filters | None = None) -> list[tuple[str, float]]:
        terms = query_terms(query)
        if not terms:
            return []
        match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
        where, params = _filter_sql(filters)
        sql = (
            "SELECT c.chunk_id, bm25(kb_fts) AS s FROM kb_fts JOIN kb_chunks c ON c.rid = kb_fts.rowid "
            "JOIN kb_documents d ON d.doc_id = c.doc_id WHERE kb_fts MATCH ?"
            + (f" AND {where}" if where else "")
            + " ORDER BY s LIMIT ?"
        )
        with self._lock:
            rows = self._db.execute(sql, [match, *params, k]).fetchall()
        return [(r[0], -float(r[1])) for r in rows]  # FTS5 bm25() is lower-is-better

    def _matrix(self) -> tuple[np.ndarray, np.ndarray]:
        if self._mat is None:
            rows = self._db.execute("SELECT rid, embedding FROM kb_chunks ORDER BY rid").fetchall()
            if rows:
                rids = np.array([r[0] for r in rows], dtype=np.int64)
                mat = np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
            else:
                rids, mat = np.zeros(0, np.int64), np.zeros((0, 1), np.float32)
            self._mat = (rids, mat)
        return self._mat

    def vector_search(self, vec: np.ndarray, k: int, filters: Filters | None = None) -> list[tuple[str, float]]:
        with self._lock:
            rids, mat = self._matrix()
            if not len(rids):
                return []
            sims = mat @ np.asarray(vec, np.float32)
            where, params = _filter_sql(filters)
            if where:
                allowed = {
                    r[0]
                    for r in self._db.execute(
                        f"SELECT c.rid FROM kb_chunks c JOIN kb_documents d ON d.doc_id=c.doc_id WHERE {where}", params
                    )
                }
                mask = np.isin(rids, np.fromiter(allowed, np.int64, len(allowed)))
                sims = np.where(mask, sims, -np.inf)
            top = np.argsort(-sims)[:k]
            top = [i for i in top if np.isfinite(sims[i])]
            if not top:
                return []
            ids = {
                r[0]: r[1]
                for r in self._db.execute(
                    f"SELECT rid, chunk_id FROM kb_chunks WHERE rid IN ({','.join('?' * len(top))})",
                    [int(rids[i]) for i in top],
                )
            }
            return [(ids[int(rids[i])], float(sims[i])) for i in top]

    def get_chunks(self, chunk_ids: list[str]) -> dict[str, tuple[Chunk, Document]]:
        if not chunk_ids:
            return {}
        with self._lock:
            rows = self._db.execute(
                "SELECT c.chunk_id, c.doc_id, c.seq, c.start_pos, c.end_pos, c.section, c.text, c.header,"
                " d.collection, d.source_keys, d.meta, d.index_hash FROM kb_chunks c JOIN kb_documents d"
                f" ON d.doc_id=c.doc_id WHERE c.chunk_id IN ({','.join('?' * len(chunk_ids))})",
                chunk_ids,
            ).fetchall()
        out = {}
        for r in rows:
            ch = Chunk(chunk_id=r[0], doc_id=r[1], seq=r[2], start=r[3], end=r[4], section=r[5], text=r[6], header=r[7])
            doc = Document(
                doc_id=r[1],
                collection=r[8],
                source_keys=json.loads(r[9]),
                meta=DocMeta.model_validate_json(r[10]),
                index_hash=r[11],
                text="",
            )
            out[r[0]] = (ch, doc)
        return out

    # ------------------------------------------------------------------ graph
    def save_graph(self, name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None:
        with self._lock:
            self._db.execute("DELETE FROM kg_nodes WHERE graph=?", (name,))
            self._db.execute("DELETE FROM kg_edges WHERE graph=?", (name,))
            self._db.executemany(
                "INSERT OR REPLACE INTO kg_nodes VALUES (?,?,?,?,?)",
                [(name, n["id"], n["type"], n.get("label", ""), json.dumps(n.get("props", {}))) for n in nodes],
            )
            self._db.executemany(
                "INSERT OR REPLACE INTO kg_edges VALUES (?,?,?,?,?)",
                [(name, e["source"], e["target"], e["type"], json.dumps(e.get("props", {}))) for e in edges],
            )
            self._db.commit()

    def load_graph(self, name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with self._lock:
            nodes = [
                {"id": r[0], "type": r[1], "label": r[2], "props": json.loads(r[3])}
                for r in self._db.execute("SELECT id, type, label, props FROM kg_nodes WHERE graph=?", (name,))
            ]
            edges = [
                {"source": r[0], "target": r[1], "type": r[2], "props": json.loads(r[3])}
                for r in self._db.execute("SELECT src, dst, type, props FROM kg_edges WHERE graph=?", (name,))
            ]
        return nodes, edges

    def stats(self) -> dict[str, Any]:
        with self._lock:
            docs = self._db.execute("SELECT collection, COUNT(*) FROM kb_documents GROUP BY collection").fetchall()
            n_chunks = self._db.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
        return {
            "backend": "sqlite",
            "path": self.path,
            "documents": dict(docs),
            "chunks": n_chunks,
            "embed_model": self._meta("embed_model"),
            "embed_dim": int(self._meta("embed_dim") or 0),
        }

    def close(self) -> None:
        self._db.close()
