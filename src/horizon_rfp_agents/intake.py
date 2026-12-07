"""Intake: a client's free-text brief -> the `RFP` the pipeline loads (`rfp.load_rfp` model).

Two steps, kept apart on purpose:

1. `extract_brief` asks a model (the existing `LLM` gateway: DeepSeek primary, cached) for a flat
   `BriefDraft`: only what the brief states, with every unstated item left null and named in `missing`.
2. `build_rfp` turns a (possibly human-edited) draft into an `RFP` deterministically and reports what is
   still missing. Nothing is invented here: a gap stays a gap until a person fills it in.

The engine behind the RFP is a retail / distribution supply-chain proposal engine. Its business case reads
eight fixed measures (K-REV ... K-OTD, in that order) and five profile figures, and gate G0 needs a budget
cap. So a draft is `ready` only when those are present; everything else is optional. `coverage` says how
well the evidence base fits the client's sector (strongest for grocery / retail supply chain).
"""

from __future__ import annotations

import io
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import SETTINGS
from .llm import LLM, spotlight
from .state import RFP

MAX_CHARS = 60_000  # long enough for any real brief; keeps one intake call cheap

# The engine's fixed measures, in the order the renderer indexes them (kpis[2] = waste, kpis[6] = OSA ...).
CANONICAL: list[dict[str, Any]] = [
    {"id": "K-REV", "name": "Annual revenue", "unit": "$M", "better": "higher"},
    {"id": "K-GM", "name": "Gross margin", "unit": "%", "better": "higher"},
    {"id": "K-WASTE", "name": "Product wastage", "unit": "$M", "better": "lower"},
    {"id": "K-LOST", "name": "Lost sales (stockouts)", "unit": "$M", "better": "lower"},
    {"id": "K-INV", "name": "Average inventory", "unit": "$M", "better": "lower"},
    {"id": "K-FA", "name": "Forecast accuracy", "unit": "%", "better": "higher"},
    {"id": "K-OSA", "name": "On-shelf availability", "unit": "%", "better": "higher"},
    {"id": "K-OTD", "name": "Supplier on-time delivery", "unit": "%", "better": "higher"},
]
CANONICAL_IDS = [k["id"] for k in CANONICAL]
PROFILE_FIELDS = {
    "revenue_usd_m": "Annual revenue ($M)",
    "stores": "Number of stores / outlets",
    "distribution_centres": "Distribution centres / warehouses",
    "skus": "Number of SKUs",
    "suppliers": "Number of suppliers",
}

# Method requirements every proposal from this engine meets (the brief's own output asks are added too).
METHOD_OUTPUTS = [
    "Evidence-backed: every claim traceable to a source",
    "Assumptions and data gaps explicitly flagged",
    "Honest view of which targets are realistic",
]

STRONG = r"grocer|supermarket|hypermarket|food retail|convenience store|fresh food"
PARTIAL = (
    r"retail|consumer goods|\bcpg\b|\bfmcg\b|wholesale|distribut|pharmac|drugstore|apparel|fashion|"
    r"e-?commerce|food service|beverage|dairy|bakery|supply chain"
)


# --------------------------------------------------------------------------- model output schema


class DraftKPI(BaseModel):
    canonical: Literal["K-REV", "K-GM", "K-WASTE", "K-LOST", "K-INV", "K-FA", "K-OSA", "K-OTD", "other"] = Field(
        description="Which engine measure this KPI is, or 'other' if none fits"
    )
    name: str
    unit: str = Field(description='"$M" for money in millions of USD, "%" for percentages, else a short unit')
    today: float | None = Field(None, description="Current value as stated; null if the brief does not say")
    target: float | None = Field(None, description="Target value as stated; null if the brief does not say")
    better: Literal["higher", "lower"] | None = None


class BriefDraft(BaseModel):
    """What the brief states. Every field the brief does not state is null / empty (never guessed)."""

    client: str | None = None
    sector: str | None = Field(None, description="Industry, e.g. 'Grocery retail'")
    region: str | None = Field(None, description="Region focus, e.g. 'GCC', 'Europe'; null if unstated")
    markets: list[str] = []
    currency: str | None = Field(None, description="ISO code the brief's figures are in, e.g. USD, SAR, EUR")
    revenue_usd_m: float | None = None
    stores: int | None = None
    distribution_centres: int | None = None
    skus: int | None = None
    suppliers: int | None = None
    context: str = Field("", description="Two or three sentences: the client's situation and what they ask for")
    kpis: list[DraftKPI] = []
    scope: list[str] = Field([], description="Statement-of-work items, one short line each")
    outputs: list[str] = Field([], description="What the client wants delivered (deck length, format ...)")
    budget_cap_usd_m: float | None = Field(None, description="Maximum total investment, USD millions")
    horizon_years: int | None = Field(None, description="Programme / target horizon in years")
    time_to_value_months: int | None = Field(None, description="Months by which benefits must be measurable")
    exclusions: list[str] = Field([], description="Things the client rules out, e.g. 'No ERP replacement'")
    other_constraints: list[str] = []
    min_slides: int | None = None
    max_slides: int | None = None
    missing: list[str] = Field([], description="Important items the brief does not state")


SYSTEM = (
    "You read a client's RFP or project brief and transcribe it into a structured record for a consulting "
    "team. Transcribe only what the text states. If a figure, target, budget, timeline or other item is not "
    "stated, leave it null or empty and name it in `missing`; never estimate, infer or fill in typical values. "
    "Convert money to USD millions only when the brief gives the exchange rate or the currency is pegged "
    "(SAR 3.75, AED 3.6725 per USD); otherwise keep the brief's figure, set `currency`, and add a `missing` "
    "note that the USD value is needed. Map each KPI to the closest engine measure: K-REV revenue, K-GM gross "
    "margin %, K-WASTE waste or shrink ($M), K-LOST lost sales from stockouts ($M), K-INV average inventory "
    "($M), K-FA forecast accuracy %, K-OSA on-shelf availability / fill rate %, K-OTD supplier on-time "
    "delivery %; use 'other' when none fits. A relative target (e.g. 'cut waste by 50%') may be turned into "
    "an absolute target only when today's value is stated."
)


# --------------------------------------------------------------------------- file text


def extract_text(name: str, data: bytes) -> str:
    """Plain text of an uploaded brief (.txt, .md, .pdf, .docx). Raises ValueError for other types."""
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext in ("txt", "md", "markdown"):
        return data.decode("utf-8", errors="replace")
    if ext == "pdf":
        from pypdf import PdfReader

        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if ext == "docx":
        import docx

        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            parts += [" | ".join(c.text for c in row.cells) for row in t.rows]
        return "\n".join(parts)
    raise ValueError(f"unsupported file type '.{ext}': use .txt, .md, .pdf or .docx")


# --------------------------------------------------------------------------- extraction


def extract_brief(text: str, llm: LLM | None = None) -> BriefDraft:
    text = text.strip()
    if not text:
        raise ValueError("the brief is empty")
    llm = llm or LLM()
    return llm.structured(
        agent="intake",
        purpose="brief_intake",
        spec=SETTINGS.profile.research,
        schema=BriefDraft,
        system=SYSTEM,
        user=f"CLIENT BRIEF:\n{spotlight('BRIEF', text[:MAX_CHARS])}",
    )


# --------------------------------------------------------------------------- draft -> RFP


class IntakeCheck(BaseModel):
    ready: bool
    blocking: list[str]  # must be filled in before a run (the engine cannot work without them)
    warnings: list[str]  # the run works, but the proposal will be weaker or less tailored
    missing: list[str]  # what the brief itself does not state (as transcribed)
    coverage: dict[str, str]  # {"level": strong|partial|weak, "note": ...}


def coverage(sector: str | None, context: str = "") -> dict[str, str]:
    s = f"{sector or ''} {context}".lower()
    if re.search(STRONG, s):
        return {"level": "strong", "note": "Grocery / food retail: the evidence base and benchmarks fit this case."}
    if re.search(PARTIAL, s):
        return {
            "level": "partial",
            "note": "Retail or distribution: the supply-chain evidence applies, but benchmarks are grocery-led; "
            "treat sector comparisons as indicative.",
        }
    return {
        "level": "weak",
        "note": "Outside retail supply chain: the evidence base is thin here, so expect more assumptions and "
        "lower-confidence benchmarks. Review every number.",
    }


def _num(x: float) -> str:
    return f"{x:g}"


def _kpi_text(k: dict[str, Any]) -> str:
    unit = k["unit"]
    if unit == "$M":
        return f"{k['name']} ${_num(k['today'])}M -> ${_num(k['target'])}M"
    if unit == "%":
        return f"{k['name']} {_num(k['today'])}% -> {_num(k['target'])}%"
    return f"{k['name']} {_num(k['today'])} -> {_num(k['target'])} {unit}".rstrip()


def build_rfp(draft: BriefDraft) -> tuple[RFP | None, IntakeCheck]:
    """Deterministically build the RFP from a draft. Returns (None, check) while blocking gaps remain."""
    blocking: list[str] = []
    warnings: list[str] = []

    if not (draft.client or "").strip():
        blocking.append("Client name")
    profile: dict[str, Any] = {"sector": draft.sector or "", "markets": draft.markets}
    for f, label in PROFILE_FIELDS.items():
        v = getattr(draft, f)
        if v is None:
            blocking.append(f"{label}: the business case and deck use it")
        else:
            profile[f] = v

    by_id: dict[str, DraftKPI] = {}
    extra: list[DraftKPI] = []
    for k in draft.kpis:
        if k.canonical != "other" and k.canonical not in by_id:
            by_id[k.canonical] = k
        else:
            extra.append(k)
    kpis: list[dict[str, Any]] = []
    for c in CANONICAL:
        k = by_id.get(c["id"])
        today = k.today if k else None
        target = k.target if k else None
        if c["id"] == "K-REV" and today is None and draft.revenue_usd_m is not None:
            today = draft.revenue_usd_m
        if today is None or target is None:
            what = (
                "today's value and target"
                if today is None and target is None
                else ("today's value" if today is None else "target")
            )
            blocking.append(f"{c['name']} ({c['unit']}): {what}")
            continue
        kpis.append({**c, "today": today, "target": target})
    # KPIs outside the engine's eight have no evidence range, so they are carried as requirements, not rated.
    extra_reqs: list[str] = []
    for k in extra:
        if k.today is None and k.target is None:
            extra_reqs.append(f"{k.name}: improve (no figures given; not rated)")
        else:
            a, b = (_num(v) if v is not None else "?" for v in (k.today, k.target))
            line = f"{k.name} {a} -> {b} {k.unit} (no evidence range; addressed but not rated)"
            extra_reqs.append(line.replace("  ", " "))
    if extra_reqs:
        warnings.append(
            f"{len(extra_reqs)} KPI(s) outside the engine's eight measures: kept as requirements, "
            "without a realism verdict"
        )
    stores = draft.stores
    if stores is not None and not 40 <= stores <= 300:
        warnings.append(
            f"{stores} stores: the cost model is sized for 50-150-store regional grocers, so review the cost lines"
        )

    if draft.budget_cap_usd_m is None:
        blocking.append("Budget cap ($M): the business case is sized against it")
    if draft.time_to_value_months is None:
        warnings.append("No time-to-value deadline: quick wins will not be tested against one")
    if not draft.region:
        warnings.append("No region: benchmarks will be global, with no regional overlay")
    if draft.currency and draft.currency.upper() != "USD":
        warnings.append(f"Figures given in {draft.currency}: check every $M field is in USD millions")
    if not draft.scope:
        warnings.append("No statement of work found: the proposal will cover the standard supply-chain scope")

    cov = coverage(draft.sector, draft.context)
    check = IntakeCheck(
        ready=not blocking, blocking=blocking, warnings=warnings, missing=list(draft.missing), coverage=cov
    )
    if blocking:
        return None, check

    reqs: list[dict[str, Any]] = []

    def req(text: str, category: str) -> None:
        reqs.append({"id": f"R-{len(reqs) + 1:02d}", "text": text, "category": category, "source": "RFP"})

    for s in draft.scope:
        req(s, "scope")
    for o in [*draft.outputs, *METHOD_OUTPUTS]:
        req(o, "output")
    for k in kpis:
        req(_kpi_text(k), "kpi")
    for t in extra_reqs:
        req(t, "kpi")

    years = draft.horizon_years or 3
    cons: list[dict[str, Any]] = []

    def con(kind: str, text: str, params: dict[str, Any] | None = None) -> None:
        cons.append({"id": f"C-{len(cons) + 1:02d}", "kind": kind, "text": text, "params": params or {}})

    con(
        "budget_cap",
        f"Total investment of at most ${_num(draft.budget_cap_usd_m)}M over {years} years",
        {"cap_usd_m": float(draft.budget_cap_usd_m), "horizon_years": years},
    )
    if draft.time_to_value_months is not None:
        con(
            "time_to_value",
            f"Measurable benefits within {draft.time_to_value_months} months",
            {"months": draft.time_to_value_months},
        )
    for e in draft.exclusions:
        con("exclusion", e)
    for o in draft.other_constraints:
        con("other", o)

    lo = draft.min_slides or 10
    hi = max(draft.max_slides or 15, lo)
    rfp = RFP.model_validate(
        {
            "version": "v1",
            "client": draft.client.strip(),
            "region": draft.region or None,
            "currency": "USD",
            "currency_notes": (
                f"Brief figures were given in {draft.currency}; shown here in USD."
                if draft.currency and draft.currency.upper() != "USD"
                else None
            ),
            "profile": profile,
            "context": draft.context or f"{draft.client} has asked for a proposal.",
            "kpis": kpis,
            "requirements": reqs,
            "constraints": cons,
            "deck": {"min_slides": lo, "max_slides": hi, "columns": 2, "aspect": "16:9"},
        }
    )
    return rfp, check


def intake(text: str, llm: LLM | None = None) -> dict[str, Any]:
    """Free text -> {draft, rfp (or None), check}: the API's /api/intake answer."""
    draft = extract_brief(text, llm)
    rfp, check = build_rfp(draft)
    return {"draft": draft.model_dump(), "rfp": rfp.model_dump() if rfp else None, "check": check.model_dump()}
