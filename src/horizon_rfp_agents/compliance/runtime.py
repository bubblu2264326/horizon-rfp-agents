"""Glue between a run (service.execute) and the compliance layer, kept here so the shared runtime code
needs only two calls: `begin_run` before the pipeline and `finish_run` after it.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from . import approval
from .classification import classify_source
from .register import build_report, write_report
from .session import ComplianceSession


def begin_run(
    run_id: str,
    run_dir: Path,
    tenant: str | None = None,
    require_approval: bool | None = None,
    actor: str | None = None,
) -> ComplianceSession:
    sess = ComplianceSession.for_run(
        run_id, runs_root=Path(run_dir).parent, tenant=tenant, require_approval=require_approval, actor=actor
    )
    for name, kind in (
        ("rfp", "rfp"),
        ("revision_request", "revision_request"),
        ("evidence_pack", "evidence"),
        ("business_case_assumptions", "business_case"),
        ("benchmarks", "benchmark"),
    ):
        sess.classify_input(name, classify_source(kind))
    sess.audit.append(
        "run_start",
        tenant=sess.tenant,
        actor=sess.actor,
        require_approval=sess.require_approval,
        redaction_enabled=sess.redactor.enabled,
        inputs=sess.inputs,
    )
    return sess


def finish_run(sess: ComplianceSession, llm: Any, run_dir: Path, status: str) -> dict[str, Any]:
    """Write compliance.json / compliance.md; open the approval gate if required.

    Returns the report. `report["human_review"]["status"] == "awaiting_approval"` tells the caller to hold
    the run in that status instead of `succeeded`.
    """
    run_dir = Path(run_dir)
    if status == "succeeded" and sess.require_approval:
        approval.request(run_dir)
    sess.audit.append("run_end", status=status, llm_calls=len(sess.calls))
    review = approval.review_state(run_dir, sess.require_approval and status == "succeeded")
    report = build_report(sess, llm.policy, llm.ctx, review=review, run_status=status)
    write_report(run_dir, report)
    return report


def finish_failed_run(sess: ComplianceSession | None, llm: Any, run_dir: Path) -> None:
    """Best effort: a failed run (e.g. a PolicyViolation) still gets its compliance report."""
    if sess is None or llm is None:
        return
    with contextlib.suppress(Exception):
        finish_run(sess, llm, run_dir, "failed")
