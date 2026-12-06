"""Tamper-evident audit log: append-only, hash-chained, one chain per run.

Each record carries `prev` (the previous record's hash) and `hash`:

    hash = SHA-256( prev || canonical_json(record without "hash") )          (no key configured)
    hash = HMAC-SHA-256(key, prev || canonical_json(...))                     (HORIZON_AUDIT_KEY set)

Changing, deleting, re-ordering or inserting any record breaks every later link, which `verify` detects.
A plain hash chain proves integrity only relative to a trusted head: the final head hash is therefore
copied into `compliance.json` and `status.json`-adjacent artefacts, and with `HORIZON_AUDIT_KEY` set an
attacker without the key cannot recompute a consistent chain (keyed hash chain, cf. Schneier & Kelsey,
"Secure Audit Logs to Support Computer Forensics", 1999; Crosby & Wallach, USENIX Security 2009).

Storage is behind a three-method interface (`AuditStore`) so the runtime's Postgres store can hold it:

    CREATE TABLE audit_log (
      run_id  text   NOT NULL,
      seq     bigint NOT NULL,
      record  jsonb  NOT NULL,
      hash    char(64) NOT NULL,
      PRIMARY KEY (run_id, seq)
    );
    -- append-only: REVOKE UPDATE, DELETE ON audit_log FROM app_role;

Records never contain prompt or response text, only their SHA-256 digests (of the redacted payload as
sent), so the audit log itself holds no personal data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

GENESIS = "0" * 64
AUDIT_FILE = "audit.jsonl"


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _link(prev: str, body: dict[str, Any], key: bytes | None) -> str:
    data = prev.encode() + canonical(body)
    if key:
        return hmac.new(key, data, hashlib.sha256).hexdigest()
    return hashlib.sha256(data).hexdigest()


def audit_key() -> bytes | None:
    k = os.getenv("HORIZON_AUDIT_KEY")
    return k.encode() if k else None


class AuditStore(Protocol):
    """Append-only storage for one or more runs' chains."""

    def append(self, run_id: str, record: dict[str, Any]) -> None: ...

    def read(self, run_id: str) -> list[dict[str, Any]]: ...

    def last(self, run_id: str) -> dict[str, Any] | None: ...


class FileAuditStore:
    """`<root>/<run_id>/audit.jsonl`, opened in append mode and fsync'ed per record."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()

    def _path(self, run_id: str) -> Path:
        p = (self.root / run_id).resolve()
        if p.parent != self.root.resolve():
            raise ValueError(f"invalid run id {run_id!r}")
        return p / AUDIT_FILE

    def append(self, run_id: str, record: dict[str, Any]) -> None:
        path = self._path(run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, sort_keys=True, ensure_ascii=False, default=str) + "\n"
        with self._lock, path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def read(self, run_id: str) -> list[dict[str, Any]]:
        path = self._path(run_id)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def last(self, run_id: str) -> dict[str, Any] | None:
        path = self._path(run_id)
        if not path.exists():
            return None
        last = None
        with path.open("rb") as f:
            for line in f:
                if line.strip():
                    last = line
        return json.loads(last) if last else None


class MemoryAuditStore:
    """In-memory store (tests, and runs started without a run folder)."""

    def __init__(self) -> None:
        self._data: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def append(self, run_id: str, record: dict[str, Any]) -> None:
        with self._lock:
            self._data.setdefault(run_id, []).append(json.loads(canonical(record)))

    def read(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self._data.get(run_id, [])]

    def last(self, run_id: str) -> dict[str, Any] | None:
        rows = self._data.get(run_id)
        return dict(rows[-1]) if rows else None


class AuditLog:
    """Writes hash-chained records for one run."""

    def __init__(self, store: AuditStore, run_id: str, key: bytes | None = None):
        self.store, self.run_id, self.key = store, run_id, key if key is not None else audit_key()
        self._lock = threading.Lock()
        last = store.last(run_id)
        self._seq = (last["seq"] + 1) if last else 0
        self._head = last["hash"] if last else GENESIS

    @property
    def head(self) -> str:
        return self._head

    @property
    def count(self) -> int:
        return self._seq

    def append(self, event: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            body = {
                "seq": self._seq,
                "ts": round(time.time(), 6),
                "run_id": self.run_id,
                "event": event,
                "keyed": bool(self.key),
                **fields,
                "prev": self._head,
            }
            body = json.loads(canonical(body))  # normalise types exactly as they will be re-read
            rec = {**body, "hash": _link(self._head, body, self.key)}
            self.store.append(self.run_id, rec)
            self._seq += 1
            self._head = rec["hash"]
            return rec


@dataclass
class VerifyResult:
    ok: bool
    records: int
    head: str
    errors: list[str]

    def to_json(self) -> dict[str, Any]:
        return {"ok": self.ok, "records": self.records, "head": self.head, "errors": self.errors}


def verify_records(
    records: list[dict[str, Any]], key: bytes | None = None, expected_head: str | None = None
) -> VerifyResult:
    errors: list[str] = []
    prev = GENESIS
    for i, rec in enumerate(records):
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec.get("seq") != i:
            errors.append(f"record {i}: sequence {rec.get('seq')} (expected {i}); a record was removed or inserted")
        if rec.get("prev") != prev:
            errors.append(f"record {i}: broken link (prev does not match the previous record's hash)")
        if rec.get("keyed") and key is None:
            errors.append(f"record {i}: chain is keyed (HMAC) but HORIZON_AUDIT_KEY is not set; cannot verify")
            break
        want = _link(rec.get("prev", ""), body, key if rec.get("keyed") else None)
        if not hmac.compare_digest(want, str(rec.get("hash", ""))):
            errors.append(
                f"record {i} (seq {rec.get('seq')}, {rec.get('event')}): content hash mismatch (record altered)"
            )
        prev = str(rec.get("hash", ""))
    head = prev
    if expected_head is not None and head != expected_head:
        errors.append("head hash differs from the anchored head (records were truncated or the chain was rewritten)")
    return VerifyResult(not errors, len(records), head, errors)


def verify_run(run_dir: Path, key: bytes | None = None) -> VerifyResult:
    """Verify `<run_dir>/audit.jsonl`, also against the head anchored in `compliance.json` if present."""
    run_dir = Path(run_dir)
    store = FileAuditStore(run_dir.parent)
    records = store.read(run_dir.name)
    anchored = None
    cj = run_dir / "compliance.json"
    if cj.exists():
        anchored_info = json.loads(cj.read_text()).get("audit", {})
        # the anchor covers the records that existed when compliance.json was written; later records
        # (e.g. an approval decision) are appended after it, so check the prefix
        n = anchored_info.get("records")
        if isinstance(n, int) and n <= len(records):
            prefix = verify_records(records[:n], key if key is not None else audit_key())
            if prefix.head != anchored_info.get("head"):
                res = verify_records(records, key if key is not None else audit_key())
                res.errors.append("anchored head in compliance.json does not match the log prefix")
                res.ok = False
                return res
        elif isinstance(n, int):
            anchored = anchored_info.get("head")
    return verify_records(records, key if key is not None else audit_key(), anchored)
