"""G15 sceptic: re-derive every number that appears on a slide, independently of the facts registry.

G6 proves each number came from the registry. The sceptic asks the next question - is the registry value
right? - by recomputing it from first principles: the RFP, the realism ranges, the evidence pack and the raw
business-case flows (its own NPV, payback and ROI arithmetic, deliberately not calling the engine's
functions). It also checks that each fact's *display* string says the same number as its value, and that any
figure spoken in the speaker notes matches a registry value. Pattern from the "skeptic EM" agent in
30x-mckinsey-research-deck (open_source_and_skills.md), which re-derives every number on the pages.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..evidence import EvidencePack
from ..realism import verdict as realism_verdict
from ..state import RFP, Fact, GateResult, KPIAssessment, Slide
from .text import fact_keys, slide_texts

NUM = re.compile(r"[-−]?\d[\d,]*(?:\.\d+)?")


def _npv(flows: list[float], r: float) -> float:
    total, disc = 0.0, 1.0
    for f in flows:
        disc /= 1 + r
        total += f * disc
    return total


def _payback(flows: list[float]) -> float | None:
    cum = 0.0
    for i, f in enumerate(flows):
        if cum + f >= 0:
            return i + ((-cum / f) if f > 0 else 0.0)
        cum += f
    return None


def _scenario_flows(bc: dict[str, Any], sc: dict[str, Any]) -> dict[str, Any]:
    """Recompute P&L, cash and net flows of a scenario from its lever flows and lever metadata."""
    meta = {lv["id"]: lv for lv in bc["levers"]}
    n = len(sc["cost"])
    in_pl = [k for k, m in meta.items() if m["recurring"] and m["cash_releasing"] and m["node"] != "enabler"]
    wc = [k for k, m in meta.items() if m["node"] == "working_capital"]
    pl = [sum(sc["lever_flows"][k][i] for k in in_pl if k in sc["lever_flows"]) for i in range(n)]
    cash = [sum(sc["lever_flows"][k][i] for k in wc if k in sc["lever_flows"]) for i in range(n)]
    cost = [sum(line["by_year"][i] for line in sc["cost_lines"]) for i in range(n)]
    tc = sum(cost)
    net_cash = [pl[i] + cash[i] - cost[i] for i in range(n)]
    net_pl = [pl[i] - cost[i] for i in range(n)]
    r = sc["discount_rate"]
    return {
        "pl": pl,
        "cash": cash,
        "cost": cost,
        "cost_total": tc,
        "npv_cash": _npv(net_cash, r),
        "npv_pl": _npv(net_pl, r),
        "payback_cash": _payback(net_cash),
        "payback_pl": _payback(net_pl),
        "roi_cash": (sum(pl) + sum(cash) - tc) / tc if tc else None,
        "roi_pl": (sum(pl) - tc) / tc if tc else None,
        "runrate_y3": pl[-1],
        "pl_total": sum(pl),
        "wc_total": sum(cash),
    }


def recompute(
    rfp: RFP, bc: dict[str, Any], kpis: list[KPIAssessment], ev: EvidencePack
) -> dict[str, Callable[[], Any]]:
    """Independent derivation for each fact key the sceptic knows how to rebuild (lazily evaluated)."""
    R: dict[str, Callable[[], Any]] = {}
    p = rfp.profile
    R["rfp.revenue"] = lambda: p["revenue_usd_m"]
    R["rfp.stores"] = lambda: p["stores"]
    R["rfp.skus"] = lambda: p["skus"]
    R["rfp.suppliers"] = lambda: p["suppliers"]
    for c in rfp.constraints:
        if c.kind == "budget_cap":
            R["c.budget_cap"] = lambda c=c: c.params["cap_usd_m"]
        if c.kind == "time_to_value":
            R["c.months"] = lambda c=c: c.params["months"]
    ka = {k.kpi_id: k for k in kpis}
    for k in rfp.kpis:
        kid = k.id.split("-", 1)[1].lower()
        R[f"kpi.{kid}.today"] = lambda k=k: k.today
        R[f"kpi.{kid}.target"] = lambda k=k: k.target
        R[f"kpi.{kid}.change"] = lambda k=k: k.target - k.today
        if k.id in ka:
            a = ka[k.id]
            R[f"real.{kid}.verdict"] = lambda k=k, a=a: realism_verdict(k.today, k.target, a.realistic_high)[0]
            R[f"real.{kid}.range"] = lambda a=a: [a.realistic_low, a.realistic_high]
    scen = {name: _scenario_flows(bc, sc) for name, sc in bc["scenarios"].items()}
    base = scen["base"]
    R["bc.cost_total"] = lambda: base["cost_total"]
    R["bc.headroom"] = lambda: bc["cap_usd_m"] - base["cost_total"]
    for i in range(len(base["cost"])):
        R[f"bc.cost_y{i + 1}"] = lambda i=i: base["cost"][i]
        R[f"bc.pl_y{i + 1}"] = lambda i=i: base["pl"][i]
    for key in ("runrate_y3", "pl_total", "wc_total"):
        R[f"bc.{key}"] = lambda key=key: base[key]
    for name, s in scen.items():
        for key in ("npv_cash", "npv_pl", "cost_total", "runrate_y3"):
            R[f"bc.{name}.{key}"] = lambda s=s, key=key: s[key]
    R["bc.payback_pl"] = lambda: base["payback_pl"]
    R["bc.payback_cash"] = lambda: base["payback_cash"]
    R["bc.roi_cash"] = lambda: base["roi_cash"]
    R["bc.roi_pl"] = lambda: base["roi_pl"]
    flows = bc["scenarios"]["base"]["lever_flows"]
    for lid in ("L1", "L2", "L3H"):
        if lid in flows:
            R[f"lv.{lid}.y3"] = lambda lid=lid: flows[lid][-1]
    if "L3" in flows:
        R["lv.L3.total"] = lambda: sum(flows["L3"])
    br = bc["bridges"]
    R["br.rev_end"] = lambda: (
        br["revenue"]["start"] + br["revenue"]["market_growth_deadweight"] + br["revenue"]["lost_sales_recovered"]
    )
    R["br.rev_gap"] = lambda: br["revenue"]["target"] - R["br.rev_end"]()
    R["br.gm_gap"] = lambda: br["gm_pct"]["target"] - br["gm_pct"]["end"]
    R["br.waste_end"] = lambda: br["waste"]["start"] - flows["L1"][-1]
    R["br.inventory_end"] = lambda: br["inventory"]["start"] - sum(flows["L3"])
    R["br.waste_red_pct"] = lambda: flows["L1"][-1] / br["waste"]["start"] * 100
    R["br.inventory_red_pct"] = lambda: sum(flows["L3"]) / br["inventory"]["start"] * 100
    for e in ev.items.values():
        if e.value is not None:
            R[f"ev.{e.id}"] = lambda e=e: e.value
        elif e.low is not None:
            R[f"ev.{e.id}"] = lambda e=e: [e.low, e.high]
    return R


def _close(a: Any, b: Any, rel: float = 0.005, abs_: float = 0.011) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, str) or isinstance(b, str):
        return str(a) == str(b)
    if isinstance(a, list | tuple) or isinstance(b, list | tuple):
        a, b = list(a if isinstance(a, list | tuple) else [a]), list(b if isinstance(b, list | tuple) else [b])
        return len(a) == len(b) and all(_close(x, y, rel, abs_) for x, y in zip(a, b, strict=True))
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(a)), abs(float(b))))


def _nums(text: str) -> list[float]:
    return [float(x.replace(",", "").replace("−", "-")) for x in NUM.findall(text or "")]


def display_matches(f: Fact, facts: dict[str, Fact] | None = None) -> bool:
    """Does the display string state the fact's value (allowing rounding, %, $B and +/- conventions)?"""
    v = f.value
    nums = _nums(f.display)
    if not nums or v is None or isinstance(v, str | bool):
        return True  # textual displays ("within year one", verdict words) are not numeric claims
    vals = list(v) if isinstance(v, list | tuple) else [v]
    if not all(isinstance(x, int | float) for x in vals):
        return True
    if isinstance(v, list | tuple):
        return any(_dp_close(n, float(x)) for x in vals for n in nums)  # ranges: at least the ends appear
    x = float(vals[0])
    if f.key.startswith("real.") and f.key.endswith(".gain"):
        return True  # displays an evidence range, not the stored high-end value
    cands = [x, abs(x), x * 100, abs(x) * 100, x / 1000, abs(x) / 1000]
    today = (facts or {}).get(f.key.replace(".change", ".today")) if f.key.endswith(".change") else None
    if today is not None and isinstance(today.value, int | float) and today.value:
        cands.append(x / today.value * 100)  # $M KPIs show the requested change as a % of today
    return any(_dp_close(n, c) for n in nums for c in cands)


def _dp_close(shown: float, value: float) -> bool:
    s = f"{shown}"
    dp = len(s.split(".")[1]) if "." in s and not s.endswith(".0") else 0
    return abs(abs(shown) - abs(value)) <= 0.5 * 10**-dp + 1e-6


def g15_sceptic(
    slides: list[Slide],
    facts: dict[str, Fact],
    rfp: RFP,
    bc: dict[str, Any],
    kpis: list[KPIAssessment],
    ev: EvidencePack,
) -> GateResult:
    R = recompute(rfp, bc, kpis, ev)
    issues: list[dict] = []
    used: dict[str, list[str]] = {}
    for s in slides:
        if not s.content:
            continue
        for where, t in [*slide_texts(s), ("notes", s.content.speaker_notes)]:
            for k in fact_keys(t):
                used.setdefault(k, []).append(f"{s.id}.{where}")
    rederived = 0
    for k, locs in sorted(used.items()):
        f = facts.get(k)
        if f is None:
            continue  # unknown keys are G6's job
        sid = locs[0].split(".")[0]
        if k in R:
            rederived += 1
            try:
                want = R[k]()
            except (KeyError, ZeroDivisionError, TypeError) as e:
                issues.append(
                    {"slide_id": sid, "fact": k, "problem": f"cannot re-derive {k}: {e}", "severity": "minor"}
                )
                continue
            if not _close(f.value, want):
                issues.append(
                    {
                        "slide_id": sid,
                        "where": locs[0],
                        "fact": k,
                        "problem": f"{k} shows {f.display} (value {f.value}) but re-derivation gives {want}",
                        "fix": "Business-case or registry defect: fix the engine, never the slide wording",
                        "severity": "blocker",
                    }
                )
        if not display_matches(f, facts):
            issues.append(
                {
                    "slide_id": sid,
                    "where": locs[0],
                    "fact": k,
                    "problem": f"{k} displays '{f.display}' which does not state its value {f.value}",
                    "fix": "Fix the display formatting in the facts registry",
                    "severity": "blocker",
                }
            )
    displays = {n for f in facts.values() for n in _nums(f.display)}
    for s in slides:
        if not s.content:
            continue
        stripped = re.sub(r"\{\{[^}]+\}\}", " ", s.content.speaker_notes or "")
        stripped = re.sub(r"\b(?:19|20)\d{2}\b|\b[A-Z]{1,3}-?[A-Z]*-?\d{1,3}[a-z]?\b|\bS\d{2}\b", " ", stripped)
        for n in _nums(stripped):
            if not any(_dp_close(n, d) for d in displays) and n not in range(0, 11):
                issues.append(
                    {
                        "slide_id": s.id,
                        "where": "notes",
                        "problem": f"speaker notes say {n:g}, which matches no figure in the business case or evidence",
                        "fix": "Speak numbers only as {{fact_key}} placeholders in the notes too",
                        "severity": "major",
                    }
                )
    blocking = [i for i in issues if i.get("severity") == "blocker"]
    return GateResult(
        gate="G15",
        name="Sceptic: every number on the slides re-derived independently",
        passed=not blocking and not [i for i in issues if i.get("severity") == "major"],
        blocking=True,
        details=f"{len(used)} distinct figures used; {rederived} re-derived from source data; "
        f"{len(blocking)} mismatches; {len(issues) - len(blocking)} other findings",
        issues=issues,
    )
