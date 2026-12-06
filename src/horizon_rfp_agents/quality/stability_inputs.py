"""Inputs that make runs stable: a headline derived from computed verdicts, and a locked lever set.

Hosted LLM APIs are not batch-invariant, so the same prompt can return different wording on every run
(Thinking Machines, 2025). The fix is to make the load-bearing decisions functions of recorded, computed
state (academic_research.md s.5): the governing thought is a template filled from the realism verdicts and
the business case, which an LLM may polish only if every key fact survives; the levers the deck is built on are
chosen by a deterministic rule and frozen once the storyline passes review, so later rounds and client
revisions reuse them instead of re-deciding.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..facts import PLACEHOLDER
from ..state import Fact, KPIAssessment, LockedLever, Locks
from .text import words

MAX_WORDS = 40  # the Pyramid critic's limit for a governing thought (critics.c_governing_thought)
NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]


def _w(n: int) -> str:
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else "many"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def headline_template(kpis: list[KPIAssessment], facts: dict[str, Fact]) -> tuple[str, list[str]]:
    """Governing thought from computed verdicts. Returns (template with {{fact_key}} placeholders, must-keep terms)."""
    unreal = [k for k in kpis if k.verdict == "Unrealistic"]
    stretch = [k for k in kpis if k.verdict == "Stretch"]
    n = len(kpis)
    must: list[str] = []
    ask = "Fund a {{bc.g0_y1}} stage-gated pilot now" if "bc.g0_y1" in facts else "Fund a stage-gated pilot now"
    if unreal:
        names = [k.name.lower() for k in unreal]
        verdict = f"{_w(len(unreal))} of your {_w(n)} targets ({_join(names)}) are not achievable"
        must += [*names, "not achievable"]
        if stretch:
            verdict += f" and {_w(len(stretch))} are stretches"
    elif stretch:
        verdict = f"{_w(len(stretch))} of your {_w(n)} targets are stretches the evidence only just supports"
        must += ["stretch"]
    else:
        verdict = f"all {_w(n)} of your targets are realistic on the evidence"
        must += ["realistic"]
    value = ""
    if "bc.payback_cash" in facts:
        value = "; the base case is modelled to pay back {{bc.payback_cash}} on cash"
    text = f"{ask}: {verdict}{value}."
    return text[0].upper() + text[1:], must


def headline_ok(candidate: str, template: str, must: list[str]) -> tuple[bool, str]:
    """A polished headline is accepted only if it keeps every placeholder and key term, adds no typed number."""
    want = sorted(PLACEHOLDER.findall(template))
    got = sorted(PLACEHOLDER.findall(candidate))
    if want != got:
        return False, f"placeholders changed: {got} vs {want}"
    if re.search(r"\d", PLACEHOLDER.sub("", candidate)):
        return False, "typed a number"
    low = candidate.lower()
    missing = [m for m in must if m.lower() not in low]
    if missing:
        return False, f"dropped key terms {missing}"
    for w in re.findall(
        r"\b(" + "|".join(NUMBER_WORDS[1:]) + r") of (?:your |the )?(" + "|".join(NUMBER_WORDS[1:]) + r")\b",
        template.lower(),
    ):
        if f"{w[0]} of" not in low:
            return False, f"dropped the count '{w[0]} of {w[1]}'"
    if len(words(candidate)) > MAX_WORDS:
        return False, f"longer than {MAX_WORDS} words"
    return True, "ok"


# --------------------------------------------------------------------------- lever lock

TTV_ORDER = {"0-6 months": 0, "6-18 months": 1, "18-36 months": 2}
MATURITY_ORDER = {"low": 0, "medium": 1, "high": 2}
CATEGORY_LEVER = {
    "waste": ("L1", "y3"),
    "lost_sales": ("L2", "y3"),
    "inventory": ("L3H", "y3"),
    "labour": ("L4", "y3"),
}


def category_value(bc: dict[str, Any], cat: str) -> float:
    lid, how = CATEGORY_LEVER.get(cat, (None, None))
    flows = bc["scenarios"]["base"]["lever_flows"]
    if not lid or lid not in flows:
        return 0.0
    return sum(flows[lid]) if how == "total" else flows[lid][-1]


def choose_levers(research: dict[str, Any], bc: dict[str, Any], max_enablers: int = 2) -> list[LockedLever]:
    """Deterministic lever set: per business-case family (ordered by recurring base-case value; inventory counts
    its recurring holding-cost saving, not the one-off cash) the lever with the
    earliest time to value, then the lowest data maturity needed, then id; then the quickest enablers."""
    pool = [(w.pillar, lv) for w in research["workstreams"] for lv in w.levers]
    key = lambda pl: (
        TTV_ORDER.get(pl[1].time_to_value, 9),
        MATURITY_ORDER.get(pl[1].data_maturity_needed, 9),
        pl[1].id,
    )
    cats = sorted(
        {lv.business_case_lever for _, lv in pool if lv.business_case_lever}, key=lambda c: (-category_value(bc, c), c)
    )
    chosen: list[LockedLever] = []
    for cat in cats:
        pillar, lv = sorted([pl for pl in pool if pl[1].business_case_lever == cat], key=key)[0]
        chosen.append(LockedLever(id=lv.id, name=lv.name, category=cat, pillar=pillar, time_to_value=lv.time_to_value))
    enablers = sorted([pl for pl in pool if not pl[1].business_case_lever], key=key)[:max_enablers]
    for pillar, lv in enablers:
        chosen.append(
            LockedLever(id=lv.id, name=lv.name, category="enabler", pillar=pillar, time_to_value=lv.time_to_value)
        )
    return chosen


def lever_block(levers: list[LockedLever], source: str) -> str:
    rows = "\n".join(f"{i + 1}. {lv.name} [{lv.category}; {lv.time_to_value}] ({lv.id})" for i, lv in enumerate(levers))
    return (
        f"\n\nLEVER SET ({source}; fixed - build the storyline on these levers, in this order, and do not swap "
        f"in others; other levers may appear only as supporting detail):\n{rows}"
    )


def load_locks(run_dir: Path | None) -> Locks | None:
    f = run_dir / "locks.json" if run_dir else None
    if f and f.exists():
        try:
            return Locks.model_validate(json.loads(f.read_text()))
        except ValueError:
            return None
    return None
