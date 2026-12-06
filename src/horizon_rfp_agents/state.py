"""Typed shared context ("blackboard") and hand-off contracts between agents.

Ownership (enforced by which node writes which field):
  Research agent  -> issue_tree, workstreams, claims, kpi_assessments, assumption_reviews
  Business-case engine (code) -> business_case, facts
  Strategy agent  -> ghost_deck, slides
  QA agent        -> gate_results, critiques
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- RFP input


class KPI(BaseModel):
    id: str  # e.g. K-OSA
    name: str
    unit: str  # "$M" | "%" | "pts"
    today: float
    target: float
    better: Literal["higher", "lower"]


class Requirement(BaseModel):
    id: str  # R-01
    text: str
    category: Literal["scope", "kpi", "constraint", "output"]
    source: str = "RFP"


class Constraint(BaseModel):
    id: str  # C-01
    text: str
    kind: Literal[
        "budget_cap",
        "time_to_value",
        "exclusion",
        "data_maturity",
        "no_harm",
        "no_double_count",
        "deck_format",
        "other",
    ]
    params: dict[str, Any] = {}


class RFP(BaseModel):
    version: str
    client: str
    profile: dict[str, Any]  # revenue, stores, DCs, SKUs, suppliers...
    context: str
    kpis: list[KPI]
    requirements: list[Requirement]
    constraints: list[Constraint]
    deck: dict[str, Any] = {"min_slides": 10, "max_slides": 15, "columns": 2}
    revision_note: str | None = None
    # Optional region focus (e.g. "GCC"). None = no regional preference (original behaviour).
    region: str | None = None
    currency: str = "USD"  # display currency; local-currency notes go in currency_notes
    currency_notes: str | None = None


# --------------------------------------------------------------------------- Evidence


class Evidence(BaseModel):
    id: str
    claim: str
    metric: str
    value: float | None = None
    unit: str = ""
    low: float | None = None
    high: float | None = None
    year: int | None = None
    geography: str = ""
    publisher: str = ""
    title: str = ""
    url: str = ""
    source_type: str = ""
    reliability: str = "C"
    quote: str
    source_file: str = ""
    topics: list[str] = []
    notes: str = ""

    def short_cite(self) -> str:
        return f"{self.publisher or self.title} ({self.year})" if self.year else (self.publisher or self.title)


# --------------------------------------------------------------------------- Research outputs (LLM schemas)


class EvidencedPoint(BaseModel):
    """A statement plus the evidence it rests on. The quote must be copied verbatim from the pack."""

    statement: str = Field(
        description="One sentence. Do NOT type numbers; describe direction/mechanism. "
        "Numbers come from the facts table."
    )
    evidence_id: str | None = Field(
        None, description="DB-xx id from the evidence pack, or null if this is a hypothesis/data gap"
    )
    quote: str | None = Field(None, description="Exact substring copied from that evidence item's quote")
    kind: Literal["evidence", "hypothesis", "data_gap"] = "evidence"


class RootCause(BaseModel):
    id: str = Field(description="RC-01, RC-02 ...")
    kpi_ids: list[str]
    title: str
    mechanism: str
    support: list[EvidencedPoint]
    diagnostic_test: str = Field(description="How the diagnostic phase would confirm/refute this with Horizon data")


class IssueTree(BaseModel):
    governing_question: str
    branches: list[dict[str, Any]] = Field(
        description="MECE branches: [{id, question, sub_questions:[...], requirement_ids:[...]}]"
    )
    root_causes: list[RootCause]


class Lever(BaseModel):
    id: str = Field(description="LV-<pillar>-<n>")
    name: str
    description: str
    kpi_ids: list[str]
    business_case_lever: str | None = Field(
        None,
        description="Which business-case lever id this feeds "
        "(waste|lost_sales|inventory|labour) or null "
        "if enabler / not separately valued",
    )
    time_to_value: Literal["0-6 months", "6-18 months", "18-36 months"]
    data_maturity_needed: Literal["low", "medium", "high"]
    support: list[EvidencedPoint]
    risks: list[str] = []


class Workstream(BaseModel):
    pillar: str
    requirement_ids: list[str]
    summary: str
    levers: list[Lever]
    data_gaps: list[str]
    out_of_scope_flags: list[str] = Field(
        default_factory=list, description="Ideas rejected because they violate a constraint"
    )


class KPIRationale(BaseModel):
    kpi_id: str
    rationale: str = Field(description="Why the computed verdict holds; no numbers typed, cite evidence ids")
    support: list[EvidencedPoint]
    measurement_note: str = Field(description="How the KPI must be defined/measured to be meaningful")


class KPIRationales(BaseModel):
    items: list[KPIRationale]


class AssumptionReview(BaseModel):
    assumption_id: str
    verdict: Literal["accept", "challenge"]
    comment: str
    evidence_ids: list[str] = []


class AssumptionReviews(BaseModel):
    reviews: list[AssumptionReview]


# --------------------------------------------------------------------------- Verified claims / facts


class Claim(BaseModel):
    id: str
    text: str
    evidence_id: str | None
    quote: str | None
    kind: str
    origin: str  # e.g. "root_cause:RC-01"
    verified: bool = False  # quote string-matched against cached source (G1)
    problem: str | None = None


class Fact(BaseModel):
    key: str
    value: Any = None
    display: str
    description: str
    provenance: Literal["rfp", "evidence", "business_case", "realism", "assumption", "config"]
    refs: list[str] = []  # evidence ids / assumption ids / rfp ids


class KPIAssessment(BaseModel):
    kpi_id: str
    name: str
    today: float
    target: float
    unit: str
    realistic_low: float
    realistic_high: float
    verdict: Literal["Realistic", "Stretch", "Unrealistic"]
    evidence_ids: list[str]
    rationale: str = ""
    measurement_note: str = ""
    range_geography: str = "Global"  # geography of the benchmark range used ("GCC" or "Global")


# --------------------------------------------------------------------------- Deck

Layout = Literal["title", "two_column", "chart_left", "table_left"]


class SlidePlan(BaseModel):
    id: str = Field(description="S01, S02 ...")
    title: str = Field(description="Action title: a full-sentence so-what, <= 15 words, no digits")
    must_prove: str
    layout: Layout
    chart: str | None = Field(None, description="For chart_left/table_left: one id from the CHARTS catalogue")
    requirement_ids: list[str]
    fact_keys: list[str] = Field(default_factory=list, description="Facts this slide will quote")
    evidence_ids: list[str] = Field(default_factory=list)


class GhostDeck(BaseModel):
    governing_thought: str
    slides: list[SlidePlan]


class Block(BaseModel):
    heading: str
    bullets: list[str] = Field(description="2-5 bullets, each <= 22 words. Numbers ONLY as {{fact_key}}")


class SlideContent(BaseModel):
    title: str = Field(description="Action title <= 15 words; numbers only as {{fact_key}}")
    left: Block | None = Field(None, description="Omit when the left column is a chart/table")
    right: Block
    takeaway: str = Field(description="One-line so-what for the bottom band, numbers only as {{fact_key}}")
    evidence_ids: list[str] = Field(description="Every DB-xx id the slide relies on")
    assumption_flags: list[str] = Field(
        default_factory=list, description="Short labels of assumptions / data gaps used"
    )
    speaker_notes: str


class Slide(BaseModel):
    id: str
    plan: SlidePlan
    content: SlideContent | None = None
    revision: int = 0


# --------------------------------------------------------------------------- QA


class GateResult(BaseModel):
    gate: str
    name: str
    passed: bool
    blocking: bool = True
    kind: Literal["code", "llm"] = "code"
    details: str = ""
    issues: list[dict[str, Any]] = []


class CritiqueIssue(BaseModel):
    slide_id: str = Field(description="S01.. or 'DECK'")
    severity: Literal["blocker", "major", "minor"]
    check: str = Field(description="Which checklist item failed")
    problem: str
    fix: str = Field(description="Concrete instruction to the owner agent")
    owner: Literal["research", "strategy"]


class ChecklistItem(BaseModel):
    """One binary checklist verdict with an evidence pointer (TICK-style decomposed evaluation)."""

    id: str = Field(description="The checklist item id exactly as given, e.g. P3")
    passed: bool
    slide_ids: list[str] = Field(
        default_factory=list, description="Slides that show the verdict (required when passed=false); 'DECK' if absent"
    )
    quote: str = Field("", description="Short verbatim span from one of those slides that shows the problem")
    note: str = ""


class Checklist(BaseModel):
    persona: str = Field(description="partner | ceo (or the critic id)")
    reasoning: str = Field(description="Think first: walk through the checklist before deciding")
    items: list[ChecklistItem] = Field(default_factory=list, description="One entry for EVERY checklist item id")
    checks: list[dict[str, Any]] = Field(
        default_factory=list, description="Leave empty; derived from items by code ({check, passed, note})"
    )
    issues: list[CritiqueIssue] = Field(default_factory=list)
    verdict: Literal["PASS", "REVISE"]


class EntailmentItem(BaseModel):
    claim_id: str
    supported: bool
    reason: str


class EntailmentResult(BaseModel):
    items: list[EntailmentItem]


class SupportItem(BaseModel):
    claim_id: str
    verdict: Literal["supported", "partial", "unsupported", "not_factual"]
    evidence_id: str | None = Field(None, description="The evidence item whose quote you relied on")
    quote: str = Field("", description="The exact span of that quote that supports (or contradicts) the claim")
    reason: str = ""


class SupportResult(BaseModel):
    items: list[SupportItem]


class CertaintyItem(BaseModel):
    sentence_id: str
    level: Literal["hedged", "moderate", "firm", "absolute"]


class CertaintyResult(BaseModel):
    items: list[CertaintyItem]


class DebatePoint(BaseModel):
    slide_id: str = Field(description="S01.. or DECK")
    point: str
    severity: Literal["blocker", "major", "minor"] = "major"


class DebateArgument(BaseModel):
    stance: Literal["bull", "bear"]
    summary: str
    points: list[DebatePoint]


class PairwiseVerdict(BaseModel):
    reasoning: str
    better: Literal["first", "second", "tie"]


class HeadlinePolish(BaseModel):
    headline: str


class LockedLever(BaseModel):
    id: str
    name: str
    category: str  # business-case lever family (waste | lost_sales | inventory | labour | enabler)
    pillar: str = ""
    time_to_value: str = ""


class Locks(BaseModel):
    """Decisions frozen once they pass review, so later rounds and revisions reuse them (stability)."""

    levers: list[LockedLever] = []
    headline_template: str = ""
    governing_thought: str = ""
    verdicts: dict[str, str] = {}
    source: str = "this run"  # or the baseline run id a revision inherited them from


class RequirementDiff(BaseModel):
    """Typed change set produced from a natural-language revised requirement."""

    summary: str
    kpi_changes: list[dict[str, Any]] = Field(default_factory=list, description="[{id, field, new_value}]")
    constraint_changes: list[dict[str, Any]] = Field(
        default_factory=list, description="[{id or null if new, kind, text, params}]"
    )
    requirement_changes: list[dict[str, Any]] = Field(
        default_factory=list, description="[{op: add|remove|edit, id, text, category}]"
    )
    deck_changes: dict[str, Any] = Field(default_factory=dict)
    out_of_scope: list[str] = Field(
        default_factory=list, description="Parts of the request that conflict with the SOW or hard constraints"
    )


class AddendumItem(BaseModel):
    slide_id: str
    issue: str
    response: str = Field(description="What the analysis now says - no numbers typed")
    support: list[EvidencedPoint] = Field(default_factory=list)
    new_data_gap: str | None = Field(None, description="If evidence is genuinely missing, the data gap to flag")


class ResearchAddendum(BaseModel):
    items: list[AddendumItem]
