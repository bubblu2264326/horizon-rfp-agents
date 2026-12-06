"""AI register + per-run compliance report.

`build_report()` turns the run's compliance session (every model call, cache hit and refusal) into
`compliance.json` (schema `horizon.compliance/v1`, documented in docs/compliance.md) and a human-readable
`compliance.md`. The structure follows what DIFC Data Protection Regulation 10 asks of deployers of
autonomous / semi-autonomous systems (notice, purpose, a register of the AI systems used, human oversight),
SDAIA's AI Ethics Principles (privacy & security, transparency, accountability, humanity) and the
cross-border transfer questions of the Saudi and UAE PDPLs.

`slide` holds ready-to-render facts for a compliance appendix slide in the deck; renderers should read
only that block (and `models`) so the report can evolve without breaking the deck.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..gateway.policy import GCC_REGIONS, Policy, RoutingContext
from .classification import DataClass
from .session import ComplianceSession

SCHEMA = "horizon.compliance/v1"
REDACTION_ENGINE = "regex + checksum (Luhn, ISO 13616) v1; names by honorific/field/tenant list"
REDACTION_LIMITS = (
    "Structured identifiers (email, GCC phone, Saudi ID/Iqama, Emirates ID, IBAN, card, secrets) are detected "
    "with checksums. Person names are caught only with an honorific, a labelled field or a tenant-supplied list; "
    "bare names in free text may pass through."
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _cross_border(region: str | None, ctx: RoutingContext) -> bool | None:
    if not region:
        return None
    if ctx.home_region:
        return region != ctx.home_region
    return None  # unknown home country: reported as in/outside GCC instead


def _models(calls: list[dict[str, Any]], ctx: RoutingContext) -> list[dict[str, Any]]:
    by: dict[tuple, dict[str, Any]] = {}
    for c in calls:
        if not c.get("endpoint"):
            continue
        k = (c["endpoint"], c.get("model"))
        m = by.setdefault(
            k,
            {
                "endpoint": c["endpoint"],
                "operator": c.get("operator"),
                "provider": c.get("provider"),
                "model": c.get("model"),
                "region": c.get("region"),
                "in_gcc": c.get("region") in GCC_REGIONS,
                "cross_border": _cross_border(c.get("region"), ctx),
                "training_on_data": c.get("training_on_data"),
                "roles": set(),
                "agents": set(),
                "purposes": set(),
                "data_classes": set(),
                "calls": 0,
                "live_calls": 0,
                "cache_hits": 0,
                "failed_calls": 0,
            },
        )
        m["roles"].add(c.get("role"))
        m["agents"].add(c.get("agent"))
        m["purposes"].add(re.sub(r"[_:]r\d+$", "", str(c.get("purpose", ""))))
        m["data_classes"].add(c.get("data_class"))
        m["calls"] += 1
        d = c.get("decision")
        m["live_calls"] += int(d == "sent")
        m["cache_hits"] += int(d == "cache_hit")
        m["failed_calls"] += int(d == "failed")
    out = []
    for m in by.values():
        out.append({**m, **{k: sorted(x for x in m[k] if x) for k in ("roles", "agents", "purposes", "data_classes")}})
    return sorted(out, key=lambda m: (-m["calls"], m["endpoint"]))


def _findings(sess: ComplianceSession, models: list[dict[str, Any]], refusals: list, review: dict, keyed: bool):
    f: list[dict[str, str]] = []
    used = {m["endpoint"]: m for m in models if m["live_calls"] or m["cache_hits"]}.values()  # one per endpoint
    trainers = [m for m in used if m["training_on_data"] != "false"]
    for m in trainers:
        f.append(
            {
                "severity": "warning",
                "code": "TRAINING_PROVIDER",
                "message": f"{m['endpoint']} ({m['operator']}) may use prompts for training "
                f"(training_on_data={m['training_on_data']}); acceptable for synthetic or public data only.",
            }
        )
    outside = [m for m in used if not m["in_gcc"]]
    for m in outside:
        f.append(
            {
                "severity": "warning",
                "code": "OUTSIDE_GCC",
                "message": f"{m['endpoint']} processes in {m['region']} (outside the GCC). Not suitable for GCC "
                "client data without a transfer basis; use residency 'gcc'.",
            }
        )
    if not sess.redactor.enabled:
        f.append(
            {"severity": "warning", "code": "REDACTION_OFF", "message": "PII redaction was disabled for this run."}
        )
    if refusals:
        f.append(
            {
                "severity": "info",
                "code": "POLICY_REFUSALS",
                "message": f"{len(refusals)} model call(s) were refused by the residency policy; no data was sent.",
            }
        )
    if review["status"] == "not_required":
        f.append(
            {
                "severity": "info",
                "code": "NO_HUMAN_GATE",
                "message": "Release did not require human approval (set HORIZON_REQUIRE_APPROVAL=1 for client work).",
            }
        )
    if not keyed:
        f.append(
            {
                "severity": "info",
                "code": "AUDIT_UNKEYED",
                "message": "Audit chain uses plain SHA-256; set HORIZON_AUDIT_KEY for an HMAC-keyed chain.",
            }
        )
    return f


def _frameworks(
    personal_sent: bool, personal_cross_border: bool, review: dict, redaction_on: bool
) -> list[dict[str, str]]:
    human = (
        "met"
        if review["status"] == "approved"
        else ("pending" if review["status"] == "awaiting_approval" else "partial")
    )
    return [
        {
            "framework": "DIFC DP Regulation 10",
            "requirement": "Register of AI systems used, with purpose and processing location",
            "status": "met",
            "evidence": "compliance.json `models` + audit.jsonl",
        },
        {
            "framework": "DIFC DP Regulation 10",
            "requirement": "Notice and explainability to the recipient",
            "status": "met",
            "evidence": "compliance appendix slide (`slide`), trace.html evidence trail",
        },
        {
            "framework": "DIFC DP Regulation 10",
            "requirement": "Human oversight before outputs are relied on",
            "status": human,
            "evidence": "`human_review`",
        },
        {
            "framework": "DIFC DP Regulation 10",
            "requirement": "Autonomous Systems Officer for high-risk processing",
            "status": "client",
            "evidence": "deployer's organisational duty",
        },
        {
            "framework": "SDAIA AI Ethics Principles",
            "requirement": "Privacy & security: minimise personal data sent to models",
            "status": "met" if redaction_on else "partial",
            "evidence": "`redaction`",
        },
        {
            "framework": "SDAIA AI Ethics Principles",
            "requirement": "Accountability & transparency: traceable decisions",
            "status": "met",
            "evidence": "hash-chained audit log, `policy.decisions`",
        },
        {
            "framework": "KSA PDPL / UAE PDPL",
            "requirement": "No cross-border transfer of personal data without a legal basis",
            "status": "met" if not personal_cross_border else "client",
            "evidence": "personal data sent: "
            + (
                "yes, in-country only"
                if personal_sent and not personal_cross_border
                else "yes"
                if personal_sent
                else "no"
            ),
        },
        {
            "framework": "KSA PDPL / UAE PDPL",
            "requirement": "DPA, sub-processor list, SCCs, controller-register filing",
            "status": "client",
            "evidence": "contractual; see docs/compliance.md",
        },
    ]


def build_report(
    sess: ComplianceSession,
    policy: Policy,
    ctx: RoutingContext,
    review: dict[str, Any] | None = None,
    run_status: str | None = None,
) -> dict[str, Any]:
    calls = sess.calls
    res = policy.residency(ctx.residency)
    models = _models(calls, ctx)
    decisions = Counter()
    refusals = []
    for c in calls:
        for d in c.get("route_decisions") or []:
            decisions[d["decision"]] += 1
        if c.get("decision") == "refused":
            refusals.append({"agent": c["agent"], "purpose": c["purpose"], "reason": c.get("error", "")[:600]})
    classes = Counter(c.get("data_class") for c in calls if c.get("decision") in ("sent", "cache_hit", "failed"))
    sent_classes = [c.get("data_class") for c in calls if c.get("decision") == "sent"]
    personal_sent = DataClass.PERSONAL.label in sent_classes
    personal_cb = any(
        c.get("data_class") == DataClass.PERSONAL.label
        and c.get("decision") == "sent"
        and _cross_border(c.get("region"), ctx) is not False
        for c in calls
    )
    redaction_totals = sess.redaction_totals()
    review = review or {
        "required": sess.require_approval,
        "status": "awaiting_approval" if sess.require_approval else "not_required",
    }
    keyed = bool(sess.audit.key)
    findings = _findings(sess, models, refusals, review, keyed)
    highest = max((DataClass.parse(x) for x in classes), default=DataClass.PUBLIC)
    regions = sorted({m["region"] for m in models if m["live_calls"] or m["cache_hits"]})
    report = {
        "schema": SCHEMA,
        "run_id": sess.run_id,
        "generated_utc": _now(),
        "run_status": run_status,
        "tenant": sess.tenant,
        "actor": sess.actor,
        "residency": {
            "profile": ctx.residency,
            "description": res.description,
            "home_region": ctx.home_region,
            "allowed_regions": list(res.allowed_regions),
            "personal_data_regions": [ctx.home_region if r == "home" else r for r in res.personal_regions],
            "training_providers_tolerated_up_to": res.allow_training_up_to.label
            if res.allow_training_up_to is not None
            else None,
            "policy_file": policy.source,
        },
        "data": {
            "inputs": dict(sess.inputs),
            "classes_processed": dict(classes),
            "highest_class": highest.label,
            "personal_data_sent_to_models": personal_sent,
        },
        "models": models,
        "redaction": {
            "enabled": sess.redactor.enabled,
            "engine": REDACTION_ENGINE,
            "totals": redaction_totals,
            "calls_with_redactions": sum(1 for c in calls if c.get("redactions")),
            "vault": "in-memory per call; never persisted",
            "limitations": REDACTION_LIMITS,
        },
        "policy": {
            "decisions": dict(decisions),
            "refusals": refusals,
            "violations": len(refusals),
        },
        "human_review": review,
        "audit": {
            "file": "audit.jsonl",
            "records": sess.audit.count,
            "head": sess.audit.head,
            "keyed": keyed,
            "verify": f"horizon audit verify {sess.run_id}",
        },
        "findings": findings,
        "frameworks": _frameworks(personal_sent, personal_cb, review, sess.redactor.enabled),
    }
    report["slide"] = slide_facts(report, regions)
    return report


def slide_facts(r: dict[str, Any], regions: list[str]) -> dict[str, Any]:
    """Short, client-facing facts for a compliance appendix slide."""
    models = [m for m in r["models"] if m["live_calls"] or m["cache_hits"]]
    red = r["redaction"]["totals"]
    hr = r["human_review"]
    return {
        "title": "How AI was used to prepare this proposal",
        "residency": r["residency"]["profile"],
        "processing_regions": regions,
        "all_processing_in_gcc": bool(models) and all(m["in_gcc"] for m in models),
        "models": [f"{m['model']} via {m['operator'] or m['endpoint']} ({m['region']})" for m in models],
        "highest_data_class": r["data"]["highest_class"],
        "personal_data_sent_to_models": r["data"]["personal_data_sent_to_models"],
        "redactions_total": sum(red.values()),
        "policy_refusals": r["policy"]["violations"],
        "human_review": hr.get("status"),
        "reviewer": hr.get("reviewer"),
        "audit_head": r["audit"]["head"][:16],
        "bullets": [
            f"Models: {', '.join(sorted({m['model'] for m in models})) or 'none'}; "
            f"processed in {', '.join(regions) or 'n/a'}.",
            f"Highest data class sent: {r['data']['highest_class']}; personal data sent to models: "
            f"{'yes' if r['data']['personal_data_sent_to_models'] else 'no'}.",
            f"{sum(red.values())} personal-data / secret item(s) masked before any model call.",
            f"Human review: {hr.get('status', 'n/a').replace('_', ' ')}"
            + (f" by {hr['reviewer']}" if hr.get("reviewer") else "")
            + ".",
            f"Every model call is in a tamper-evident audit log (head {r['audit']['head'][:12]}…).",
        ],
    }


def render_markdown(r: dict[str, Any]) -> str:
    L = [f"# AI use and compliance — run {r['run_id']}", ""]
    rs = r["residency"]
    L += [
        f"- **Residency profile:** `{rs['profile']}` — {rs['description']}",
        f"- **Tenant:** {r['tenant'] or '—'} (home region {rs['home_region'] or 'not set'}); actor {r['actor']}",
        f"- **Highest data class processed:** {r['data']['highest_class']}; personal data sent to models: "
        f"{'yes' if r['data']['personal_data_sent_to_models'] else 'no'}",
        f"- **Human review:** {r['human_review'].get('status')}"
        + (f" by {r['human_review'].get('reviewer')}" if r["human_review"].get("reviewer") else ""),
        f"- **Audit chain:** {r['audit']['records']} records, head `{r['audit']['head']}` "
        f"({'HMAC-keyed' if r['audit']['keyed'] else 'SHA-256'}); verify with `{r['audit']['verify']}`",
        "",
        "## AI register (models used)",
        "",
        "| Endpoint | Operator | Model | Region | In GCC | Trains on prompts | Roles | Data classes "
        "| Live | Cached | Failed |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for m in r["models"]:
        L.append(
            f"| {m['endpoint']} | {m['operator'] or ''} | {m['model']} | {m['region']} | "
            f"{'yes' if m['in_gcc'] else 'no'} | "
            f"{m['training_on_data']} | {', '.join(m['roles'])} | {', '.join(m['data_classes'])} | {m['live_calls']} | "
            f"{m['cache_hits']} | {m['failed_calls']} |"
        )
    L += ["", "## Inputs and classification", ""]
    for k, v in r["data"]["inputs"].items():
        L.append(f"- {k}: **{v}**")
    rd = r["redaction"]
    L += [
        "",
        "## Redaction",
        "",
        f"Enabled: {'yes' if rd['enabled'] else 'NO'}. Engine: {rd['engine']}. "
        f"Items masked: {sum(rd['totals'].values())} {json.dumps(rd['totals']) if rd['totals'] else ''} across "
        f"{rd['calls_with_redactions']} call(s). Placeholders are restored in outputs from an in-memory vault that is "
        "never persisted.",
        "",
        f"_Limitations:_ {rd['limitations']}",
        "",
        "## Policy decisions",
        "",
        f"Route decisions: {json.dumps(r['policy']['decisions'])}. Refused calls: {r['policy']['violations']}.",
    ]
    for x in r["policy"]["refusals"]:
        L.append(f"- {x['agent']}/{x['purpose']}: {x['reason']}")
    L += ["", "## Findings", ""]
    L += [f"- **{f['severity']}** `{f['code']}`: {f['message']}" for f in r["findings"]] or ["- none"]
    L += ["", "## Framework mapping", "", "| Framework | Requirement | Status | Evidence |", "|---|---|---|---|"]
    L += [f"| {x['framework']} | {x['requirement']} | {x['status']} | {x['evidence']} |" for x in r["frameworks"]]
    L += [
        "",
        "_Status `client` = the client's or deployer's responsibility (contracts, officers, filings); see "
        "docs/compliance.md. This report is generated from the run's audit log and is not legal advice._",
        "",
    ]
    return "\n".join(L)


def write_report(run_dir: Path, report: dict[str, Any]) -> None:
    run_dir = Path(run_dir)
    (run_dir / "compliance.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    (run_dir / "compliance.md").write_text(render_markdown(report), encoding="utf-8")


def models_by_role(report: dict[str, Any]) -> dict[str, list[str]]:  # convenience for renderers
    out: dict[str, list[str]] = defaultdict(list)
    for m in report.get("models", []):
        for role in m["roles"]:
            out[role].append(m["model"])
    return dict(out)
