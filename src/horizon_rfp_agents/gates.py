"""Deterministic quality gates (no LLM). Each returns a GateResult; blocking failures route work back.

G0 RFP parsed            G1 claims grounded        G2 requirement coverage
G3 business-case rules   G4 cap + time-to-value    G5 scope (no ERP/POS replacement)
G6 number provenance     G7 realism labels         G9 format budgets         G10 must-cover sections
G12 client language      G13 claim strength        G15 sceptic recomputation
(G8 support, G11 Partner/CEO panel and G14 method critics use LLMs: agents/qa.py, quality/)
"""

from __future__ import annotations

import re
from typing import Any

from .business_case import check_invariants
from .evidence import EvidencePack
from .facts import PLACEHOLDER, render_text
from .quality.claim_strength import g13_claim_strength
from .quality.sceptic import g15_sceptic
from .quality.text import slide_texts as _texts
from .state import RFP, Claim, Fact, GateResult, KPIAssessment, Slide

ALLOWED_TOKENS = re.compile(
    r"\b(?:(?:19|20)\d{2}|[A-Z]{1,3}-?[A-Z]*-?\d{1,3}[a-z]?|S\d{2}|Q[1-4]|L\d[A-Z]?|E\d|G[0-9]{1,2}|"
    r"M[0-9]|16:9|(?i:phase|wave|stage|tranche|gate)[ -]\d)\b"
)
DIGIT = re.compile(r"\d")
NEGATION = re.compile(
    r"\b(no|not|nothing|none|neither|nor|without|never|avoid\w*|rather than|instead of|exclud\w*|keep\w*|retain\w*|"
    r"preserv\w*|leav\w*|on top of|alongside|around|wrap\w*|integrat\w* with|reject\w*|declin\w*|rul\w* out|"
    r"defer\w*|forgo\w*|refus\w*|out of scope)\b",
    re.I,
)
# Negation that follows the phrase: "Replacing the ERP is out of scope", "ERP replacement is not needed".
NEGATION_AFTER = re.compile(
    r"^\W{0,3}\s*(\w+\s+){0,4}?(is|are|was|would be|stays?|remains?)\s+(not|never|out of scope|excluded|unnecessary|"
    r"off the table|ruled out|rejected)\b|^\W{0,3}\s*(not needed|out of scope|excluded|ruled out|rejected)\b",
    re.I,
)


def g0_rfp(rfp: RFP) -> GateResult:
    probs = []
    if not rfp.kpis:
        probs.append("no KPIs")
    if not any(c.kind == "budget_cap" for c in rfp.constraints):
        probs.append("no budget cap constraint")
    ids = [r.id for r in rfp.requirements] + [c.id for c in rfp.constraints]
    if len(ids) != len(set(ids)):
        probs.append("duplicate ids")
    return GateResult(
        gate="G0",
        name="RFP parsed into typed requirements and constraints",
        passed=not probs,
        details=f"{len(rfp.requirements)} requirements, {len(rfp.constraints)} constraints, "
        f"{len(rfp.kpis)} KPIs" + (f"; problems: {probs}" if probs else ""),
    )


def g1_grounding(claims: list[Claim], slides: list[Slide], ev: EvidencePack) -> GateResult:
    ev_claims = [c for c in claims if c.kind == "evidence"]
    bad = [c for c in ev_claims if not c.verified]
    issues = [
        {
            "claim_id": c.id,
            "evidence_id": c.evidence_id,
            "problem": c.problem,
            "origin": c.origin,
            "action": "dropped - not passed to Strategy",
        }
        for c in bad
    ]
    unknown = []
    for s in slides:
        if s.content:
            for e in s.content.evidence_ids:
                if e not in ev:
                    unknown.append({"slide_id": s.id, "problem": f"cites unknown evidence id {e}"})
    rate = (len(ev_claims) - len(bad)) / len(ev_claims) if ev_claims else 1.0
    return GateResult(
        gate="G1",
        name="Claims grounded: verbatim quote matches cached source",
        passed=not unknown,
        details=f"{len(ev_claims) - len(bad)}/{len(ev_claims)} evidenced claims verified "
        f"({rate:.0%}); {len(bad)} dropped; {len(unknown)} unknown citations on slides",
        issues=issues + unknown,
    )


def g2_coverage(rfp: RFP, slides: list[Slide]) -> GateResult:
    covered = {r for s in slides for r in s.plan.requirement_ids}
    missing = [r.id for r in rfp.requirements if r.id not in covered]
    return GateResult(
        gate="G2",
        name="Every requirement covered by at least one slide",
        passed=not missing,
        details=f"{len(rfp.requirements) - len(missing)}/{len(rfp.requirements)} covered",
        issues=[{"slide_id": "DECK", "problem": f"requirement {m} not covered"} for m in missing],
    )


def g3_business_case(bc_engine, bc_out: dict[str, Any]) -> GateResult:
    errs = check_invariants(bc_engine, bc_out)
    return GateResult(
        gate="G3",
        name="Business-case invariants (no double counting, margin basis, ceilings, sums)",
        passed=not errs,
        details="15 invariants checked" if not errs else "; ".join(errs),
        issues=[{"slide_id": "DECK", "problem": e} for e in errs],
    )


def g4_constraints(bc_out: dict[str, Any]) -> GateResult:
    probs = []
    for n, s in bc_out["scenarios"].items():
        if s["cost_total"] > bc_out["cap_usd_m"] + 1e-9:
            probs.append(f"{n} case investment {s['cost_total']:.2f} > cap {bc_out['cap_usd_m']}")
    if not bc_out["early_levers"]:
        probs.append(f"no cash-releasing benefit measurable within {bc_out['time_to_value_months']} months")
    desc = {n: s["descoped"] for n, s in bc_out["scenarios"].items() if s["descoped"]}
    return GateResult(
        gate="G4",
        name="Investment cap in every scenario; benefits measurable in time",
        passed=not probs,
        details=(
            "; ".join(probs)
            if probs
            else f"all scenarios <= ${bc_out['cap_usd_m']}M; early levers: "
            f"{[lev['id'] + '@m' + str(lev['month']) for lev in bc_out['early_levers']]}; "
            f"descoping disclosed: {desc or 'none needed'}"
        ),
        issues=[{"slide_id": "DECK", "problem": p} for p in probs],
    )


def g5_scope(rfp: RFP, slides: list[Slide]) -> GateResult:
    pats = []
    for c in rfp.constraints:
        if c.kind == "exclusion":
            pats += [re.compile(p, re.I) for p in c.params.get("forbidden_patterns", [])]
    issues = []
    for s in slides:
        for where, t in _texts(s):
            for p in pats:
                for m in p.finditer(t):
                    window = t[max(0, m.start() - 60) : m.start()]
                    after = t[m.end() : m.end() + 60]
                    negated = NEGATION.search(window) or NEGATION.search(m.group(0)) or NEGATION_AFTER.search(after)
                    if not negated:
                        issues.append(
                            {
                                "slide_id": s.id,
                                "where": where,
                                "problem": f"scope breach: '{m.group(0)}' proposes a forbidden change",
                                "fix": "Remove; integrate with existing ERP/POS instead",
                            }
                        )
    return GateResult(
        gate="G5",
        name="Scope: no ERP/POS replacement or other excluded work",
        passed=not issues,
        details=f"{len(pats)} forbidden patterns checked; {len(issues)} breaches",
        issues=issues,
    )


def g6_numbers(slides: list[Slide], facts: dict[str, Fact]) -> GateResult:
    issues = []
    for s in slides:
        for where, t in _texts(s):
            stripped = ALLOWED_TOKENS.sub("", PLACEHOLDER.sub("", t))
            if DIGIT.search(stripped):
                issues.append(
                    {
                        "slide_id": s.id,
                        "where": where,
                        "text": t,
                        "problem": "number typed directly (not from the facts registry)",
                        "fix": "Replace every number with a {{fact_key}} placeholder or remove it",
                    }
                )
            _, _, unknown = render_text(t, facts)
            for k in unknown:
                issues.append(
                    {
                        "slide_id": s.id,
                        "where": where,
                        "problem": f"unknown fact key {{{{{k}}}}}",
                        "fix": "Use only keys listed in FACTS",
                    }
                )
    return GateResult(
        gate="G6",
        name="Number provenance: every number on a slide comes from the facts registry",
        passed=not issues,
        details=f"{len(issues)} violations",
        issues=issues,
    )


KPI_ALIASES = {
    "K-REV": ["revenue"],
    "K-GM": ["gross margin"],
    "K-WASTE": ["waste", "wastage"],
    "K-LOST": ["lost sales"],
    "K-INV": ["inventory"],
    "K-FA": ["forecast accuracy"],
    "K-OSA": ["on-shelf availability", "availability", "osa"],
    "K-OTD": ["on-time", "otd", "otif"],
}
VERDICT_WORDS = [
    ("unrealistic", "Unrealistic"),
    ("not achievable", "Unrealistic"),
    ("stretch", "Stretch"),
    ("realistic", "Realistic"),
    ("achievable", "Realistic"),
]


def g7_realism(slides: list[Slide], kpis: list[KPIAssessment], facts: dict[str, Fact]) -> GateResult:
    comp = {k.kpi_id: k.verdict for k in kpis}
    issues = []
    for s in slides:
        for where, t in _texts(s):
            rendered, _, _ = render_text(t, facts)
            for clause in re.split(r"[;.]|\s-\s|:", rendered.lower()):
                hits = [
                    kid
                    for kid, al in KPI_ALIASES.items()
                    if any(re.search(r"\b" + re.escape(a) + r"\b", clause) for a in al)
                ]
                if len(hits) != 1:
                    continue
                said = next((v for w, v in VERDICT_WORDS if re.search(r"\b" + w + r"\b", clause)), None)
                if said and said != comp[hits[0]] and not re.search(r"\b(not|only|partly|partially)\b", clause):
                    issues.append(
                        {
                            "slide_id": s.id,
                            "where": where,
                            "text": rendered,
                            "problem": f"labels {hits[0]} '{said}' but computed verdict is '{comp[hits[0]]}'",
                            "fix": f"Use the computed verdict {{{{real.{hits[0].split('-', 1)[1].lower()}.verdict}}}}",
                        }
                    )
    return GateResult(
        gate="G7",
        name="Realism labels match code-computed verdicts",
        passed=not issues,
        details=f"{len(issues)} mismatches",
        issues=issues,
    )


def g9_format(rfp: RFP, slides: list[Slide], facts: dict[str, Fact]) -> GateResult:
    issues = []
    n = len(slides)
    lo, hi = rfp.deck.get("min_slides", 10), rfp.deck.get("max_slides", 15)
    if not lo <= n <= hi:
        issues.append({"slide_id": "DECK", "problem": f"{n} slides, required {lo}-{hi}"})
    for s in slides:
        c = s.content
        if not c:
            issues.append({"slide_id": s.id, "problem": "slide has no content"})
            continue
        title, _, _ = render_text(c.title, facts)
        if len(title.split()) > 18:
            issues.append(
                {
                    "slide_id": s.id,
                    "problem": f"title {len(title.split())} words (max 18)",
                    "fix": "Shorten the action title",
                }
            )
        for side in ("left", "right"):
            b = getattr(c, side)
            if b is None:
                if side == "left" and s.plan.layout in ("two_column",):
                    issues.append({"slide_id": s.id, "problem": "two_column slide missing left column"})
                continue
            if len(b.bullets) > 5:
                issues.append(
                    {
                        "slide_id": s.id,
                        "problem": f"{side} has {len(b.bullets)} bullets (max 5)",
                        "fix": "Merge or cut bullets",
                    }
                )
            for t in b.bullets:
                r, _, _ = render_text(t, facts)
                if len(r.split()) > 30:
                    issues.append(
                        {
                            "slide_id": s.id,
                            "problem": f"{side} bullet {len(r.split())} words (max 30)",
                            "fix": "Tighten the bullet",
                        }
                    )
    return GateResult(
        gate="G9",
        name="Format: 10-15 slides, two columns, word budgets",
        passed=not issues,
        details=f"{n} slides; {len(issues)} budget violations",
        issues=issues,
    )


def g10_must_cover(slides: list[Slide]) -> GateResult:
    def has(words, charts=()):
        for s in slides:
            blob = (s.plan.title + " " + s.plan.must_prove + " " + (s.content.title if s.content else "")).lower()
            if any(w in blob for w in words) or (s.plan.chart in charts):
                return True
        return False

    need = {
        "target realism": has(["realis", "achievable"], ("kpi_realism_table",)),
        "benefits / value": has(["benefit", "value"], ("benefit_waterfall", "revenue_bridge")),
        "investment & ROI": has(["invest", "npv", "payback", "roi"], ("scenario_table", "investment_profile")),
        "roadmap": has(["roadmap", "phase", "wave"], ("roadmap_table",)),
        "risks": has(["risk"]),
        "assumptions & data gaps": has(["assumption", "data gap"]),
        "root causes": has(["root cause", "cause"]),
        "benchmarks": has(["benchmark"], ("benchmark_table",)),
    }
    flags = sum(len(s.content.assumption_flags) for s in slides if s.content)
    missing = [k for k, v in need.items() if not v]
    if flags == 0:
        missing.append("no slide flags any assumption")
    return GateResult(
        gate="G10",
        name="Must-cover: realism, value, investment, roadmap, risks, assumptions",
        passed=not missing,
        details=f"missing: {missing}" if missing else f"all sections present; {flags} assumption/data-gap flags",
        issues=[{"slide_id": "DECK", "problem": f"deck lacks {m}"} for m in missing],
    )


# Our own machinery must never leak onto a client slide.
INTERNAL_JARGON = re.compile(
    r"\b(registry|registr(?:y|ies) verdicts?|fact[ _]?keys?|placeholders?|pipeline|"
    r"digest|claim ids?|CL-\w+|ghost deck)",
    re.I,
)


def g12_client_language(slides: list[Slide]) -> GateResult:
    issues = []
    for s in slides:
        for where, t in _texts(s):
            for m in INTERNAL_JARGON.finditer(t):
                issues.append(
                    {
                        "slide_id": s.id,
                        "where": where,
                        "problem": f"internal term '{m.group(0)}' on a client slide",
                        "fix": "Rephrase in the client's language (e.g. 'our assessment', 'the evidence')",
                    }
                )
    return GateResult(
        gate="G12",
        name="Client language: no internal system vocabulary on slides",
        passed=not issues,
        details=f"{len(issues)} internal terms found",
        issues=issues,
    )


def run_code_gates(rfp, bc_engine, bc_out, claims, slides, facts, kpis, ev, llm_levels=None) -> list[GateResult]:
    return [
        g0_rfp(rfp),
        g1_grounding(claims, slides, ev),
        g2_coverage(rfp, slides),
        g3_business_case(bc_engine, bc_out),
        g4_constraints(bc_out),
        g5_scope(rfp, slides),
        g6_numbers(slides, facts),
        g7_realism(slides, kpis, facts),
        g9_format(rfp, slides, facts),
        g10_must_cover(slides),
        g12_client_language(slides),
        g13_claim_strength(slides, facts, kpis, ev, llm_levels),
        g15_sceptic(slides, facts, rfp, bc_out, kpis, ev),
    ]


# Console-facing catalogue (served by /api/config): every gate, its tier, whether it blocks, what it checks.
GATE_CATALOGUE = [
    {"gate": "G0", "kind": "code", "blocking": True, "checks": "RFP parsed into typed requirements, constraints, KPIs"},
    {
        "gate": "G1",
        "kind": "code",
        "blocking": True,
        "checks": "Each quote matches its cached source; slides cite known ids",
    },
    {"gate": "G2", "kind": "code", "blocking": True, "checks": "Every requirement covered by a slide"},
    {"gate": "G3", "kind": "code", "blocking": True, "checks": "Business-case invariants (no double counting, sums)"},
    {"gate": "G4", "kind": "code", "blocking": True, "checks": "Investment cap in every scenario; benefits in time"},
    {"gate": "G5", "kind": "code", "blocking": True, "checks": "Scope: no ERP/POS replacement or excluded work"},
    {"gate": "G6", "kind": "code", "blocking": True, "checks": "Number provenance: no typed numbers on slides"},
    {"gate": "G7", "kind": "code", "blocking": True, "checks": "Realism labels match computed verdicts"},
    {
        "gate": "G8",
        "kind": "llm",
        "blocking": False,
        "checks": "Support: atomic claims entailed by their quotes; two verifiers remove a claim",
    },
    {"gate": "G9", "kind": "code", "blocking": True, "checks": "10-15 slides, two columns, word budgets"},
    {"gate": "G10", "kind": "code", "blocking": True, "checks": "Must-cover sections present"},
    {"gate": "G11-partner", "kind": "llm", "blocking": True, "checks": "Partner sign-off: judge panel, binary items"},
    {"gate": "G11-ceo", "kind": "llm", "blocking": True, "checks": "Client CEO sign-off: 7-point CEO rubric, panel"},
    {"gate": "G12", "kind": "code", "blocking": True, "checks": "No internal system vocabulary on slides"},
    {
        "gate": "G13",
        "kind": "code",
        "blocking": True,
        "checks": "Claim strength: wording no stronger than evidence grade and realism verdict",
    },
    {
        "gate": "G14-*",
        "kind": "code+llm",
        "blocking": False,
        "checks": "Method critics: Pyramid, Storyboard tests, Strategy kernel, Chart craft, Story, Domain, Procurement",
    },
    {"gate": "G15", "kind": "code", "blocking": True, "checks": "Sceptic: every number re-derived from source data"},
]
