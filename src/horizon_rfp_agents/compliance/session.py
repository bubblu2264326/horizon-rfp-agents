"""Per-run compliance context: who the run is for, which residency rules apply, the redactor, the audit
chain, and a running summary of every model call (the raw material of the AI register).
"""

from __future__ import annotations

import os
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .audit import AuditLog, AuditStore, FileAuditStore, MemoryAuditStore
from .classification import DataClass
from .redaction import Redactor


def _flag(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def redactor_from_env() -> Redactor:
    names_file = os.getenv("HORIZON_REDACT_NAMES_FILE")
    names: tuple[str, ...] = ()
    if names_file and Path(names_file).exists():
        names = tuple(n.strip() for n in Path(names_file).read_text(encoding="utf-8").splitlines() if n.strip())
    return Redactor(enabled=_flag("HORIZON_REDACTION", True), names=names)


@dataclass
class ComplianceSession:
    run_id: str
    audit: AuditLog
    tenant: str | None = None
    actor: str = "system"
    redactor: Redactor = field(default_factory=redactor_from_env)
    base_class: DataClass = DataClass.CONFIDENTIAL  # every agent prompt carries RFP content
    require_approval: bool = False
    residency: str | None = None  # explicit override; else tenant / env
    inputs: dict[str, str] = field(default_factory=dict)  # input name -> data class label
    _calls: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # ------------------------------------------------------------------ factories
    @classmethod
    def for_run(
        cls,
        run_id: str,
        runs_root: Path | None = None,
        store: AuditStore | None = None,
        tenant: str | None = None,
        actor: str | None = None,
        require_approval: bool | None = None,
        residency: str | None = None,
    ) -> ComplianceSession:
        if store is None:
            store = FileAuditStore(runs_root) if runs_root is not None else MemoryAuditStore()
        return cls(
            run_id=run_id,
            audit=AuditLog(store, run_id),
            tenant=tenant or os.getenv("HORIZON_TENANT") or None,
            actor=actor or os.getenv("HORIZON_ACTOR") or "system",
            require_approval=_flag("HORIZON_REQUIRE_APPROVAL") if require_approval is None else require_approval,
            residency=residency,
        )

    @classmethod
    def ephemeral(cls) -> ComplianceSession:
        """For ad-hoc LLM use outside a run (revision preview, tests): in-memory audit chain."""
        return cls.for_run("adhoc", store=MemoryAuditStore())

    # ------------------------------------------------------------------ recording
    def classify_input(self, name: str, cls_: DataClass) -> None:
        self.inputs[name] = cls_.label

    def record(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self._calls.append(entry)

    @property
    def calls(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._calls)

    def redaction_totals(self) -> dict[str, int]:
        c: Counter = Counter()
        for e in self.calls:
            c.update(e.get("redactions") or {})
        return dict(c)
