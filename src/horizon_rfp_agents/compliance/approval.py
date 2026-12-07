"""Human-in-the-loop release gate.

A run configured with `require_approval` (per run, or `HORIZON_REQUIRE_APPROVAL=1`) finishes in status
`awaiting_approval` instead of `succeeded`. The deck is not downloadable until a named reviewer approves
it; a rejection sets `rejected`. Each decision is appended to the run's hash-chained audit log and
reflected in `compliance.json` (`human_review`).

State lives in `<run>/approval.json`:

    {"required": true, "status": "awaiting_approval" | "approved" | "rejected",
     "requested_utc": "...", "reviewer": "...", "decided_utc": "...", "note": "..."}
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from .audit import AuditLog, FileAuditStore

APPROVAL_FILE = "approval.json"
# artefacts withheld until approval: the client-facing deliverables
GATED_ARTEFACTS = frozenset({"deck.pptx", "deck.pdf", "deck.html", "story.html"})

_lock = threading.Lock()


class ApprovalError(RuntimeError):
    def __init__(self, msg: str, code: int = 409):
        super().__init__(msg)
        self.code = code


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def state(run_dir: Path) -> dict[str, Any] | None:
    f = Path(run_dir) / APPROVAL_FILE
    return json.loads(f.read_text()) if f.exists() else None


def request(run_dir: Path) -> dict[str, Any]:
    st = {"required": True, "status": "awaiting_approval", "requested_utc": _now()}
    (Path(run_dir) / APPROVAL_FILE).write_text(json.dumps(st, indent=1))
    return st


def review_state(run_dir: Path, required: bool) -> dict[str, Any]:
    return state(run_dir) or {"required": required, "status": "awaiting_approval" if required else "not_required"}


def is_released(run_dir: Path) -> bool:
    st = state(run_dir)
    return st is None or st.get("status") == "approved"


def decide(
    run_dir: Path,
    decision: Literal["approve", "reject"],
    reviewer: str,
    note: str = "",
) -> dict[str, Any]:
    """Record a reviewer's decision. Raises ApprovalError if the run is not awaiting approval."""
    run_dir = Path(run_dir)
    if not reviewer or not reviewer.strip():
        raise ApprovalError("a named reviewer is required", 422)
    with _lock:
        st = state(run_dir)
        if st is None or st.get("status") != "awaiting_approval":
            raise ApprovalError(f"run {run_dir.name} is not awaiting approval (status: {st and st.get('status')})")
        st.update(
            status="approved" if decision == "approve" else "rejected",
            reviewer=reviewer.strip(),
            decided_utc=_now(),
            note=note,
        )
        (run_dir / APPROVAL_FILE).write_text(json.dumps(st, indent=1))
        AuditLog(FileAuditStore(run_dir.parent), run_dir.name).append(
            "human_review", decision=st["status"], reviewer=st["reviewer"], note=note[:2000]
        )
        # reflect the decision in status.json and compliance.json (the audit anchor there is left untouched)
        sf = run_dir / "status.json"
        if sf.exists():
            s = json.loads(sf.read_text())
            s["status"] = "succeeded" if decision == "approve" else "rejected"
            s.setdefault("summary", {})["human_review"] = st["status"]
            sf.write_text(json.dumps(s, indent=1))
        cf = run_dir / "compliance.json"
        if cf.exists():
            from .register import render_markdown, slide_facts

            r = json.loads(cf.read_text())
            r["human_review"] = st
            for fw in r.get("frameworks", []):
                if fw["requirement"].startswith("Human oversight"):
                    fw["status"] = "met" if st["status"] == "approved" else "partial"
            r["findings"] = [f for f in r.get("findings", []) if f["code"] != "NO_HUMAN_GATE"]
            r["slide"] = slide_facts(r, r.get("slide", {}).get("processing_regions", []))
            cf.write_text(json.dumps(r, indent=1, ensure_ascii=False, default=str))
            (run_dir / "compliance.md").write_text(render_markdown(r), encoding="utf-8")
            from ..render import refresh_deck

            refresh_deck(run_dir)  # the deck's compliance appendix shows the recorded decision
        return st
