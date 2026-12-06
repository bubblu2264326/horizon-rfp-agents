"""Ingestion: load -> clean -> chunk -> contextual header -> embed -> index.

* **Dedupe by content hash.** A document's id is the hash of its cleaned text (scoped by collection), so
  the evidence pack's shared sources (e.g. one GMA report cited by DB-19, DB-20 and DB-22) are stored and
  embedded once and carry all citing evidence ids.
* **Incremental.** Each document has an ``index_hash`` over text + header metadata + chunker version +
  embedding model. Re-running ingestion embeds only new or changed documents and (with ``prune``) drops
  documents whose sources disappeared. New evidence items are picked up generically from
  ``evidence.yaml`` - no code change when the pack grows.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .chunking import (
    CHUNKER_VERSION,
    Block,
    ContextWriter,
    chunk_text,
    contextual_header,
    find_normalized,
    join_blocks,
)
from .embeddings import Embedder
from .loaders import SUPPORTED, load_file, split_source_header
from .models import DocMeta, Document
from .stores import KBStore

log = logging.getLogger(__name__)


@dataclass
class SourceSpec:
    """One input to ingestion before dedupe: a source key, its structural blocks and its metadata."""

    source_key: str
    blocks: list[Block]
    meta: DocMeta
    keep_intact: list[str] = field(default_factory=list)  # phrases (e.g. evidence quotes) never split across chunks


@dataclass
class IngestReport:
    collection: str
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # source keys that could not be loaded (with reason)
    sources: int = 0
    chunks_embedded: int = 0
    seconds: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "collection": self.collection,
            "sources": self.sources,
            "documents": {
                "added": len(self.added),
                "updated": len(self.updated),
                "unchanged": len(self.unchanged),
                "removed": len(self.removed),
            },
            "chunks_embedded": self.chunks_embedded,
            "skipped": self.skipped,
            "seconds": round(self.seconds, 2),
        }


def _merge(metas: list[DocMeta]) -> DocMeta:
    first = metas[0].model_copy(deep=True)
    for m in metas[1:]:
        first.evidence_ids += [e for e in m.evidence_ids if e not in first.evidence_ids]
        first.topics += [t for t in m.topics if t not in first.topics]
    first.topics = sorted(first.topics)
    return first


class Ingestor:
    def __init__(
        self,
        store: KBStore,
        embedder: Embedder,
        context_writer: ContextWriter | None = None,
        contextual_headers: bool = True,
    ):
        self.store, self.embedder, self.context_writer = store, embedder, context_writer
        self.contextual_headers = contextual_headers  # False only for ablation (docs/knowledge.md eval)
        self.store.ensure_model(embedder.name, embedder.dim)

    # ------------------------------------------------------------------ generic
    def ingest(self, collection: str, specs: list[SourceSpec], prune: bool = False) -> IngestReport:
        t0 = time.perf_counter()
        rep = IngestReport(collection=collection, sources=len(specs))
        grouped: dict[str, dict[str, Any]] = {}
        for sp in specs:
            text, marks = join_blocks(sp.blocks)
            if not text.strip():
                rep.skipped.append(f"{sp.source_key}: no extractable text")
                continue
            doc_id = hashlib.sha256(f"{collection}\0{text}".encode()).hexdigest()[:32]
            g = grouped.setdefault(doc_id, {"text": text, "marks": marks, "metas": [], "keys": [], "keep": []})
            g["metas"].append(sp.meta)
            g["keys"].append(sp.source_key)
            g["keep"] += sp.keep_intact

        existing = self.store.documents(collection)
        # Data residency: an (external) LLM context writer only ever sees the public evidence collection.
        writer = self.context_writer if collection == "evidence" else None
        for doc_id, g in grouped.items():
            meta = _merge(g["metas"])
            keys = sorted(set(g["keys"]))
            ctx = ("llm" if writer else "det") if self.contextual_headers else "none"
            ih = hashlib.sha256(
                json.dumps(
                    [doc_id, meta.model_dump(mode="json"), CHUNKER_VERSION, self.embedder.name, ctx], sort_keys=True
                ).encode()
            ).hexdigest()
            old = existing.get(doc_id)
            if old and old["index_hash"] == ih:
                if sorted(old["source_keys"]) != keys:
                    self.store.set_source_keys(doc_id, keys)
                rep.unchanged.append(doc_id)
                continue
            doc = Document(
                doc_id=doc_id, collection=collection, source_keys=keys, meta=meta, text=g["text"], index_hash=ih
            )
            protect = [loc for q in g["keep"] if (loc := find_normalized(doc.text, q))]
            chunks = chunk_text(doc_id, doc.text, g["marks"], protect)
            for c in chunks if self.contextual_headers else []:
                extra = writer(meta, doc.text, c.text) if writer else ""
                c.header = contextual_header(meta, c.section, extra)
            vecs = self.embedder.embed_documents([c.indexed_text for c in chunks])
            self.store.upsert_document(doc, chunks, vecs)
            rep.chunks_embedded += len(chunks)
            (rep.updated if old else rep.added).append(doc_id)
            log.info("indexed %s (%d chunks) from %s", doc_id[:10], len(chunks), keys[0])

        if prune:
            for doc_id in set(existing) - set(grouped):
                self.store.delete_document(doc_id)
                rep.removed.append(doc_id)
        rep.seconds = time.perf_counter() - t0
        return rep

    # ------------------------------------------------------------------ evidence pack
    def ingest_evidence_pack(self, evidence_yaml: Path, prune: bool = True) -> IngestReport:
        """Index every item of ``evidence.yaml`` (current and future fields handled generically).

        Items whose cached source file is missing are indexed from their claim + quote so they stay
        searchable; the report lists them under ``skipped`` for follow-up.
        """
        raw = yaml.safe_load(evidence_yaml.read_text()) or []
        base = evidence_yaml.parent
        specs: list[SourceSpec] = []
        missing: list[str] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            eid = str(item["id"])
            meta = evidence_meta(item)
            src = base / str(item.get("source_file") or "")
            if item.get("source_file") and src.is_file():
                head, body = split_source_header(src.read_text(errors="ignore"))
                if not meta.url:
                    meta.url = head.get("SOURCE-URL", "")
                specs.append(SourceSpec(f"evidence:{eid}", [Block(body)], meta, [str(item.get("quote") or "")]))
            else:
                missing.append(f"evidence:{eid}: cached source missing, indexed claim + quote only")
                body = f"{item.get('claim', '')}\n\n{item.get('quote', '')}"
                specs.append(SourceSpec(f"evidence:{eid}", [Block(body)], meta))
        rep = self.ingest("evidence", specs, prune=prune)
        rep.skipped += missing
        return rep

    # ------------------------------------------------------------------ client uploads
    def ingest_paths(
        self, paths: list[Path], collection: str = "client", defaults: DocMeta | None = None, prune: bool = False
    ) -> IngestReport:
        """Index files or directories (PDF, DOCX, XLSX/CSV, MD/TXT, HTML).

        Metadata per file comes from an optional sidecar ``<file>.meta.yaml`` (same keys as DocMeta),
        falling back to ``defaults`` and the file name as title.
        """
        files: list[Path] = []
        for p in paths:
            p = Path(p)
            if p.is_dir():
                files += sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED)
            else:
                files.append(p)
        specs: list[SourceSpec] = []
        bad: list[str] = []
        for f in files:
            try:
                blocks = load_file(f)
            except Exception as e:  # report, don't abort the batch
                bad.append(f"file:{f}: {type(e).__name__}: {e}")
                continue
            meta = (defaults or DocMeta(source_type="client", reliability="B")).model_copy(deep=True)
            side = f.with_name(f.name + ".meta.yaml")
            if side.exists():
                meta = meta.model_copy(update=yaml.safe_load(side.read_text()) or {})
            if not meta.title:
                meta.title = f.stem.replace("_", " ")
            specs.append(SourceSpec(f"file:{f.resolve()}", blocks, meta))
        rep = self.ingest(collection, specs, prune=prune)
        rep.skipped = bad + rep.skipped
        return rep


def evidence_meta(item: dict[str, Any]) -> DocMeta:
    year = item.get("year")
    try:
        year = int(year) if year is not None else None
    except (TypeError, ValueError):
        year = None
    return DocMeta(
        title=str(item.get("title") or ""),
        publisher=str(item.get("publisher") or ""),
        year=year,
        geography=str(item.get("geography") or ""),
        source_type=str(item.get("source_type") or ""),
        reliability=str(item.get("reliability") or "C").upper()[:1],
        url=str(item.get("url") or ""),
        topics=[str(t) for t in (item.get("topics") or [])],
        evidence_ids=[str(item["id"])],
    )
