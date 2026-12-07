"""G13 claim strength: the certainty of the wording must not exceed the strength of what backs it.

Overconfidence - recommending further than the evidence supports - is the top failure of LLMs on realistic
consulting tasks (Top-MC benchmark, Nov 2026). This gate classifies the certainty of every outcome claim on a
slide with a deterministic lexicon (optionally upgraded by an LLM classifier) and compares it with the
strongest wording its anchors allow:

    anchor                                         strongest wording allowed
    evidence graded A or B (ev.* or cited)         firm      ("peers cut waste by ...", "will")
    evidence graded C                              moderate  ("a study reports", "is expected to")
    evidence graded D (vendor / unverified)        hedged    ("could", "a vendor claims", "up to")
    business-case projection (bc.*, lv.*, br.*)   moderate  ("our base case models", "is expected to")
    client target with verdict Realistic           firm
    client target with verdict Stretch             moderate
    client target with verdict Unrealistic         hedged
    absolute wording ("guarantee", "eliminate")    never allowed for outcomes

Only *outcome* claims are checked (something that moves a KPI, value or cash). Actions under our control
("we will run a pilot in two regions") may be firm.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..evidence import EvidencePack
from ..state import Fact, GateResult, KPIAssessment, Slide
from .text import claim_texts, fact_keys, rendered

LEVELS = ["hedged", "moderate", "firm", "absolute"]
H, M, F, A = range(4)

ABSOLUTE = re.compile(
    r"\b(guarantee[sd]?|guaranteeing|certain(?:ly)?|definitely|undoubtedly|always|eliminat\w+|"
    r"zero (?:stockouts?|waste|risk)|risk[- ]free|no risk|without (?:any )?risk|ensures?|ensuring|"
    r"will (?:certainly|definitely|surely)|fully (?:solve|fix)\w*)\b",
    re.I,
)
HEDGE = re.compile(
    r"\b(could|may|might|up to|as much as|potential(?:ly)?|possible|possibly|hypothes\w+|if\b|aim(?:s|ing)? to|"
    r"to be (?:tested|validated|confirmed|proven)|subject to|pending|indicative|unverified|vendor[- ]reported|"
    r"vendor claims?|claims?\b|self[- ]reported|we (?:believe|estimate)|in the pilot|range of|upside|would|risks?)\b",
    re.I,
)
MODERATE = re.compile(
    r"\b(expected|expect(?:s|ing)?|should|likely|projected|forecasts? to|modell?ed|"
    r"base case|estimated?|estimates|typically|on track|plan(?:s|ned)? to|"
    r"reports?|reported|found|finds|suggests?|according to|studies|study|survey|benchmarks? show|peers? (?:saw|achieved))\b",
    re.I,
)
FIRM_MODAL = re.compile(r"\b(will|shall|delivers?|achieves?|is set to|are set to|commit(?:s|ted)? to)\b", re.I)
# Outcome verbs: things that move a KPI, value or cash (as opposed to actions we control).
OUTCOME = re.compile(
    r"\b(deliver\w*|achiev\w*|reach\w*|increas\w*|reduc\w*|cut(?:s|ting)?|rais\w*|lift\w*|improv\w*|"
    r"generat\w*|releas\w*|sav(?:e|es|ed|ing)s?|recover\w*|grow\w*|boost\w*|halv\w*|doubl\w*|hit(?:s|ting)?|"
    r"pays? back|payback|return\w*|fall\w*|drop\w*|eliminat\w*|captur\w*|unlock\w*|add(?:s|ing)?)\b",
    re.I,
)
PRESENT_OUTCOME = re.compile(
    r"\b(delivers|achieves|reaches|increases|reduces|cuts|raises|lifts|improves|generates|releases|saves|"
    r"recovers|grows|boosts|halves|doubles|hits|pays back|returns|falls|drops|eliminates|captures|unlocks)\b",
    re.I,
)
TARGET_WORD = re.compile(r"\btargets?\b", re.I)
# A sentence that says the target will be MISSED is not a promise to hit it.
SHORTFALL = re.compile(
    r"\b(short of|below|miss(?:es|ing)?|not (?:reach|hit|achiev|meet)\w*|unrealistic|not achievable|gap to|"
    r"instead of|rather than|falls? short|cannot|can't|won't|will not)\b",
    re.I,
)
MODELLED_PREFIXES = ("bc.", "lv.", "br.")

# Sentences that are not outcome promises, so wording strength does not apply (found on the first live GCC run):
# 1. stating a computed realism verdict or a shortfall: "margin, accuracy and availability are out of reach" is
#    the code's conclusion about the client's target, not a claim that we will move a KPI;
VERDICT_STATEMENT = re.compile(
    r"\b(not achievable|unachievable|unrealistic|out of reach|short of|falls? short|stretch(?:es)?|"
    r"not (?:reach|hit|achiev|meet)\w*|do(?:es)? not (?:reach|hit|meet|achieve)|cannot|can't|won't|will not|"
    r"miss(?:ed|es)?|not equally attainable|only .{0,40}\b(?:reaches|meets|hits)\b|bracket\w*)",
    re.I,
)
# 2. the ask: how much the client funds and when tranches release is a decision, not a forecast.
ASK = re.compile(
    r"\b(we ask|our ask|the ask|we request|we propose|tranches?|stage[- ]gated|fund(?:ing|s)?\b|commit(?:s|ted)? "
    r"\$|invest(?:ment)? of|further spend|balance of)",
    re.I,
)
BENEFIT = re.compile(r"\b(profit|benefit|saving|cash release|ebitda|margin|npv|payback|pays back|return)\b", re.I)


def exempt(text: str) -> str | None:
    """Why a sentence is outside G13's scope (None if it is an outcome claim to be checked)."""
    if VERDICT_STATEMENT.search(text or ""):
        return "states a computed verdict or shortfall"
    if ASK.search(text or "") and not BENEFIT.search(text or "") and not kpis_in(text):
        return "states the funding ask"
    return None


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
GRADE_CAP = {"A": F, "B": F, "C": M, "D": H}
VERDICT_CAP = {"Realistic": F, "Stretch": M, "Unrealistic": H}
FIX = {
    H: "Hedge it: 'could', 'up to', 'to be tested in the pilot', or attribute it ('a vendor reports')",
    M: "Calibrate it: 'is expected to', 'our base case models', 'peers achieved' - not 'will'",
    F: "Remove the absolute wording ('guarantee', 'eliminate', 'ensure'); state the expected outcome",
}


@dataclass
class Strength:
    level: int
    markers: list[str]


def classify(text: str) -> Strength:
    """Certainty of a sentence from its wording alone (lexicon). Hedges win over modals; absolutes win over all."""
    t = text or ""
    if m := ABSOLUTE.findall(t):
        return Strength(A, [x if isinstance(x, str) else x[0] for x in m])
    if m := HEDGE.findall(t):
        return Strength(H, list(m))
    firm = FIRM_MODAL.findall(t)
    if m := MODERATE.findall(t):
        return Strength(M, list(m))
    if firm:
        return Strength(F, firm)
    if m := PRESENT_OUTCOME.findall(t):
        return Strength(F, list(m))  # bare present tense asserts the outcome as fact
    return Strength(M, [])  # unmarked statement (no outcome modal): neutral


def is_outcome(text: str) -> bool:
    return bool(OUTCOME.search(text or ""))


def kpis_in(text: str) -> list[str]:
    low = (text or "").lower()
    return [k for k, al in KPI_ALIASES.items() if any(re.search(r"\b" + re.escape(a) + r"\b", low) for a in al)]


def allowed_level(
    raw: str, slide: Slide, facts: dict[str, Fact], kpis: dict[str, KPIAssessment], ev: EvidencePack
) -> tuple[int, list[str]]:
    """Strongest wording the sentence's anchors allow, and why. Lower of all anchors wins."""
    caps: list[tuple[int, str]] = []
    keys = fact_keys(raw)
    for k in keys:
        if k.startswith("ev."):
            e = ev.get(k[3:])
            if e:
                caps.append((GRADE_CAP.get(e.reliability, M), f"{e.id} graded {e.reliability}"))
        elif k.startswith(MODELLED_PREFIXES):
            caps.append((M, f"{k} is a business-case projection"))
        elif k.startswith("kpi.") and k.endswith(".target") and not SHORTFALL.search(raw):
            kid = "K-" + k.split(".")[1].upper()
            if kid in kpis:
                caps.append((VERDICT_CAP[kpis[kid].verdict], f"{kid} target is {kpis[kid].verdict}"))
        elif k.startswith("real.") and (k.endswith(".range") or k.endswith(".gain")):
            kid = "K-" + k.split(".")[1].upper()
            if kid in kpis:
                grades = [ev.get(e).reliability for e in kpis[kid].evidence_ids if ev.get(e)]
                worst = max(grades) if grades else "C"  # 'D' > 'A' lexically: worst grade
                caps.append((GRADE_CAP.get(worst, M), f"{kid} evidence range rests on grade {worst}"))
    # Talking about hitting a client target in words ("we will hit the availability target")
    if TARGET_WORD.search(raw) and not SHORTFALL.search(raw):
        for kid in kpis_in(rendered(raw, facts)):
            if kid in kpis:
                caps.append((VERDICT_CAP[kpis[kid].verdict], f"{kid} target is {kpis[kid].verdict}"))
    # A quantified outcome with no anchor of its own leans on the slide's citations: use the best grade cited.
    if not caps and keys and slide.content and slide.content.evidence_ids:
        grades = [ev.get(e).reliability for e in slide.content.evidence_ids if ev.get(e)]
        if grades:
            best = min(grades)
            caps.append((GRADE_CAP.get(best, M), f"slide cites evidence graded {best} at best"))
    if not caps:
        return F, ["direction only, no quantified anchor"]
    lvl = min(c for c, _ in caps)
    return lvl, [why for c, why in caps if c == lvl]


def check_slide(
    slide: Slide,
    facts: dict[str, Fact],
    kpis: dict[str, KPIAssessment],
    ev: EvidencePack,
    llm_levels: dict[str, int] | None = None,
) -> list[dict]:
    issues = []
    for where, raw in claim_texts(slide):
        text = rendered(raw, facts)
        if not is_outcome(text) or exempt(text):
            continue
        st = classify(raw)
        sid = f"{slide.id}.{where}"
        level = max(st.level, (llm_levels or {}).get(sid, -1))
        cap, why = allowed_level(raw, slide, facts, kpis, ev)
        cap = min(cap, F)  # absolute wording is never allowed for an outcome
        if level > cap:
            issues.append(
                {
                    "slide_id": slide.id,
                    "where": where,
                    "sentence_id": sid,
                    "text": text,
                    "wording": LEVELS[level],
                    "allowed": LEVELS[cap],
                    "markers": st.markers,
                    "problem": f"claim worded as {LEVELS[level]} ({', '.join(map(str, st.markers)) or 'assertive'}) "
                    f"but its backing only supports {LEVELS[cap]} wording: {'; '.join(why)}",
                    "fix": FIX[cap],
                }
            )
    return issues


def outcome_sentences(slides: list[Slide], facts: dict[str, Fact]) -> list[dict]:
    """Outcome sentences for the optional LLM certainty classifier."""
    out = []
    for s in slides:
        for where, raw in claim_texts(s):
            text = rendered(raw, facts)
            if is_outcome(text):
                out.append({"sentence_id": f"{s.id}.{where}", "text": text})
    return out


def g13_claim_strength(
    slides: list[Slide],
    facts: dict[str, Fact],
    kpis: list[KPIAssessment],
    ev: EvidencePack,
    llm_levels: dict[str, int] | None = None,
) -> GateResult:
    km = {k.kpi_id: k for k in kpis}
    issues = [i for s in slides for i in check_slide(s, facts, km, ev, llm_levels)]
    n = len(outcome_sentences(slides, facts))
    return GateResult(
        gate="G13",
        name="Claim strength: wording no stronger than the evidence grade and realism verdict",
        passed=not issues,
        details=f"{n} outcome claims checked; {len(issues)} overclaims"
        + (" (lexicon + LLM classifier)" if llm_levels else " (lexicon)"),
        issues=issues,
    )
