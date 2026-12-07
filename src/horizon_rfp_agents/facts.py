"""Facts registry: the ONLY source of numbers on slides.

Agents write `{{fact_key}}` placeholders; the renderer substitutes the display value and gate G6
rejects any digit an LLM typed itself. Every fact carries provenance (RFP, evidence id, business-case
output, realism range, assumption) so each number on a slide is traceable.
"""

from __future__ import annotations

import re
from typing import Any

from .evidence import EvidencePack
from .rfp import client_short
from .state import RFP, Fact, KPIAssessment

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")


def money(v: float, dp: int = 1) -> str:
    sign = "\u2212" if v < 0 else ""  # typographic minus: "-$2.3M", never "$-2.3M"
    v = abs(v)
    return f"{sign}${v:,.{dp}f}M" if v < 1000 else f"{sign}${v / 1000:,.2f}B"


def pct(v: float, dp: int = 0) -> str:
    return f"{v:.{dp}f}%"


def _kpi_val(unit: str, v: float) -> str:
    if unit == "$M":
        return money(v, 1 if v % 1 else 0)
    return pct(v, 1 if v % 1 else 0)


def unit_suffix(unit: str) -> tuple[str, str]:
    """(prefix, suffix) for an evidence unit string like pct_of_sales, pp, days, usd_million_per_year."""
    u = (unit or "").lower()
    if u.startswith("usd_million"):
        return "$", "M"
    if u.startswith("usd_billion"):
        return "$", "B"
    if u.startswith("aed_billion"):
        return "AED ", "B"
    if u.startswith("multiple_of"):
        return "", "x"
    if u.startswith("pct") or u in ("%", "percent"):
        return "", "%"
    if u in ("pp", "pts", "percentage points"):
        return "", " pts"
    if u.startswith("days"):
        return "", " days"
    if u == "ratio":
        return "", "x"
    return "", f" {unit}" if unit else ""


def ev_display(e) -> str:
    pre, suf = unit_suffix(e.unit)
    if e.value is not None:
        return f"{pre}{e.value:g}{suf}"
    if e.low is not None and e.high is not None:
        return f"{pre}{e.low:g}-{pre}{e.high:g}{suf}"
    return f"{pre}{e.low:g}{suf}+"


def build_facts(rfp: RFP, ev: EvidencePack, bc: dict[str, Any], kpis: list[KPIAssessment]) -> dict[str, Fact]:
    F: dict[str, Fact] = {}

    def add(key, value, display, desc, prov, refs=()):
        F[key] = Fact(key=key, value=value, display=display, description=desc, provenance=prov, refs=list(refs))

    p = rfp.profile
    who = client_short(rfp)
    add("rfp.revenue", p["revenue_usd_m"], money(p["revenue_usd_m"], 0), f"{who} annual revenue today", "rfp", ["RFP"])
    add("rfp.stores", p["stores"], f"{p['stores']:,}", "Number of stores", "rfp", ["RFP"])
    add("rfp.dcs", p["distribution_centres"], str(p["distribution_centres"]), "Distribution centres", "rfp", ["RFP"])
    add("rfp.skus", p["skus"], f"{p['skus']:,}", "SKUs", "rfp", ["RFP"])
    add("rfp.suppliers", p["suppliers"], f"{p['suppliers']:,}", "Suppliers", "rfp", ["RFP"])
    for c in rfp.constraints:
        if c.kind == "budget_cap":
            add(
                "c.budget_cap",
                c.params["cap_usd_m"],
                money(c.params["cap_usd_m"], 0),
                f"Investment cap over {c.params.get('horizon_years', 3)} years",
                "rfp",
                [c.id],
            )
            add(
                "c.horizon_years",
                c.params.get("horizon_years", 3),
                str(c.params.get("horizon_years", 3)),
                "Programme horizon (years)",
                "rfp",
                [c.id],
            )
        if c.kind == "time_to_value":
            add("c.months", c.params["months"], str(c.params["months"]), "Months to measurable benefit", "rfp", [c.id])

    ka = {k.kpi_id: k for k in kpis}
    for k in rfp.kpis:
        kid = k.id.split("-", 1)[1].lower()
        add(f"kpi.{kid}.today", k.today, _kpi_val(k.unit, k.today), f"{k.name} today", "rfp", [k.id])
        add(f"kpi.{kid}.target", k.target, _kpi_val(k.unit, k.target), f"{k.name} 3-year target", "rfp", [k.id])
        if k.unit == "%":
            ch = f"{k.target - k.today:+.0f} pts"
        else:
            ch = f"{(k.target - k.today) / k.today * 100:+.0f}%"
        add(f"kpi.{kid}.change", k.target - k.today, ch, f"{k.name} requested change", "rfp", [k.id])
        a = ka[k.id]
        lo, hi = sorted([a.realistic_low, a.realistic_high])
        rng = f"{money(lo, 1)}-{money(hi, 1)}" if k.unit == "$M" else f"{lo:g}-{hi:g}%"
        add(
            f"real.{kid}.range",
            [a.realistic_low, a.realistic_high],
            rng,
            f"Evidence-backed 3-year range for {k.name}",
            "realism",
            a.evidence_ids,
        )
        add(
            f"real.{kid}.verdict",
            a.verdict,
            a.verdict,
            f"Computed realism verdict for {k.name}",
            "realism",
            a.evidence_ids,
        )
        if k.unit == "%":
            add(
                f"real.{kid}.gain",
                a.realistic_high - k.today,
                f"{a.realistic_low - k.today:+g} to {a.realistic_high - k.today:+g} pts",
                f"Evidence-backed gain for {k.name}",
                "realism",
                a.evidence_ids,
            )
        else:
            g_lo = (a.realistic_low - k.today) / k.today * 100
            g_hi = (a.realistic_high - k.today) / k.today * 100
            add(
                f"real.{kid}.gain",
                g_hi,
                f"{g_lo:+.0f}% to {g_hi:+.0f}%",
                f"Evidence-backed change for {k.name}",
                "realism",
                a.evidence_ids,
            )

    s = bc["scenarios"]
    b, lo_, hi_ = s["base"], s["low"], s["high"]
    add(
        "bc.cost_total",
        b["cost_total"],
        money(b["cost_total"], 2),
        "3-year investment, base case incl. contingency",
        "business_case",
        ["CO-*"],
    )
    add(
        "bc.headroom",
        bc["cap_usd_m"] - b["cost_total"],
        money(bc["cap_usd_m"] - b["cost_total"], 2),
        "Headroom under the investment cap (base)",
        "business_case",
    )
    # Stage-gated funding: what is committed at the start (gate G0 lines) versus released only after the
    # pilot readout (G1) or wave-1 results (G2). Contingency is allocated pro rata.
    cont = next((ln for ln in b["cost_lines"] if ln["id"] == "CO-CONT"), None)
    base_lines = [ln for ln in b["cost_lines"] if ln["id"] != "CO-CONT"]
    sub_total = sum(sum(ln["by_year"]) for ln in base_lines) or 1.0
    cont_rate = sum(cont["by_year"]) / sub_total if cont else 0.0
    for gate, label in (("G0", "committed at the start"), ("G1", "released only after the pilot readout")):
        lines = [ln for ln in base_lines if ln.get("gate") == gate]
        total = sum(sum(ln["by_year"]) for ln in lines) * (1 + cont_rate)
        y1 = sum(ln["by_year"][0] for ln in lines) * (1 + cont_rate)
        key = gate.lower()
        add(
            f"bc.{key}_total",
            total,
            money(total, 2),
            f"3-year spend {label} (base, incl. contingency)",
            "business_case",
            [ln["id"] for ln in lines],
        )
        add(
            f"bc.{key}_y1",
            y1,
            money(y1, 2),
            f"Year-1 spend {label} (base, incl. contingency)",
            "business_case",
            [ln["id"] for ln in lines],
        )
    for i in range(3):
        add(
            f"bc.cost_y{i + 1}",
            b["cost"][i],
            money(b["cost"][i], 2),
            f"Investment in year {i + 1} (base)",
            "business_case",
        )
        add(
            f"bc.pl_y{i + 1}",
            b["pl_benefit"][i],
            money(b["pl_benefit"][i], 1),
            f"Recurring P&L benefit year {i + 1} (base)",
            "business_case",
        )
    add(
        "bc.runrate_y3",
        b["runrate_y3"],
        money(b["runrate_y3"], 1),
        "Recurring profit run-rate in year 3 (base)",
        "business_case",
    )
    add(
        "bc.pl_total",
        b["pl_total"],
        money(b["pl_total"], 1),
        "3-year cumulative recurring P&L benefit (base)",
        "business_case",
    )
    add(
        "bc.wc_total",
        b["wc_total"],
        money(b["wc_total"], 1),
        "One-off cash released from inventory (base)",
        "business_case",
    )
    for nm, sc in (("base", b), ("low", lo_), ("high", hi_)):
        add(
            f"bc.{nm}.npv_cash",
            sc["npv_cash"],
            money(sc["npv_cash"], 1),
            f"3-year NPV incl. inventory cash, {nm} case, {sc['discount_rate']:.0%}",
            "business_case",
        )
        add(
            f"bc.{nm}.npv_pl",
            sc["npv_pl"],
            money(sc["npv_pl"], 1),
            f"3-year NPV on recurring profit only (excl. inventory cash), {nm} case",
            "business_case",
        )
        add(
            f"bc.{nm}.cost_total",
            sc["cost_total"],
            money(sc["cost_total"], 2),
            f"3-year investment, {nm} case",
            "business_case",
        )
        add(
            f"bc.{nm}.runrate_y3",
            sc["runrate_y3"],
            money(sc["runrate_y3"], 1),
            f"Year-3 profit run-rate, {nm} case",
            "business_case",
        )
    pb = b["payback_pl_yrs"]
    add(
        "bc.payback_pl",
        pb,
        f"{pb:.1f} years" if pb is not None else "beyond 3 years",
        "Payback on recurring profit only (base)",
        "business_case",
    )
    pbc = b["payback_cash_yrs"]
    add(
        "bc.payback_cash",
        pbc,
        "within year one" if pbc is not None and pbc < 1 else f"{pbc} years",
        "Payback including inventory cash release (base)",
        "business_case",
    )
    add(
        "bc.roi_cash",
        b["roi_cash"]["value"],
        f"{b['roi_cash']['value'] * 100:.0f}% (3-yr, cash basis)",
        "3-year ROI incl. inventory cash",
        "business_case",
    )
    add(
        "bc.roi_pl",
        b["roi_pl"]["value"],
        f"{b['roi_pl']['value'] * 100:.0f}% (3-yr, profit basis)",
        "3-year ROI on recurring profit only",
        "business_case",
    )
    add(
        "bc.switch_pl",
        bc["switching_value_pl"],
        pct(bc["switching_value_pl"] * 100),
        "Benefit shortfall at which profit-only NPV turns negative",
        "business_case",
    )
    add(
        "bc.discount_rate",
        b["discount_rate"],
        pct(b["discount_rate"] * 100),
        "Discount rate used",
        "assumption",
        ["A-config"],
    )
    add(
        "bc.rollout_scope",
        b["rollout_scope"],
        f"{b['rollout_scope'] * 100:.0f}%",
        "Share of the planned year-2/3 rollout funded under the cap (base)",
        "business_case",
    )
    add(
        "bc.low.descoped",
        ", ".join(lo_["descoped"]) or "none",
        ", ".join(lo_["descoped"]) or "none",
        "Cost lines descoped in the low case to stay under the cap",
        "business_case",
    )
    for lid in ("L1", "L2", "L3H"):
        add(
            f"lv.{lid}.y3",
            b["lever_flows"][lid][-1],
            money(b["lever_flows"][lid][-1], 1),
            f"Lever {lid} year-3 annual benefit (base)",
            "business_case",
            [lid],
        )
    add(
        "lv.L3.total",
        sum(b["lever_flows"]["L3"]),
        money(sum(b["lever_flows"]["L3"]), 1),
        "Inventory cash release over 3 years (base)",
        "business_case",
        ["L3"],
    )

    br = bc["bridges"]
    add(
        "br.market_growth",
        br["revenue"]["market_growth_deadweight"],
        money(br["revenue"]["market_growth_deadweight"], 1),
        "Revenue growth from the market alone (deadweight, no programme credit)",
        "business_case",
        ["DB-66", "DB-79"],
    )
    add(
        "br.recovered_rev",
        br["revenue"]["lost_sales_recovered"],
        money(br["revenue"]["lost_sales_recovered"], 1),
        "Revenue recovered from fewer stockouts by year 3 (base)",
        "business_case",
    )
    add(
        "br.rev_end",
        br["revenue"]["end"],
        money(br["revenue"]["end"], 0),
        "Projected year-3 revenue (base)",
        "business_case",
    )
    add(
        "br.rev_gap", br["revenue"]["gap"], money(br["revenue"]["gap"], 0), "Gap to the revenue target", "business_case"
    )
    add(
        "br.gm_end",
        br["gm_pct"]["end"],
        pct(br["gm_pct"]["end"], 1),
        "Projected year-3 gross margin (base)",
        "business_case",
    )
    add(
        "br.gm_uplift",
        br["gm_pct"]["waste_reduction_pts"],
        f"+{br['gm_pct']['waste_reduction_pts']:.1f} pts",
        "Gross-margin uplift from the programme (base)",
        "business_case",
    )
    add(
        "br.gm_gap",
        br["gm_pct"]["gap_pts"],
        f"{br['gm_pct']['gap_pts']:.1f} pts",
        "Gap to the gross-margin target",
        "business_case",
    )
    add(
        "br.gm_dollars_needed",
        br["gm_pct"]["margin_dollars_needed_at_target"],
        money(br["gm_pct"]["margin_dollars_needed_at_target"], 2),
        "Extra gross margin needed from margin RATE to hit 30% at the target revenue",
        "business_case",
    )
    for k in ("waste", "lost_sales", "inventory"):
        add(
            f"br.{k}_red_pct",
            br[k]["reduction_pct"],
            # Shown unsigned: the sentence carries the direction ("waste falls 19%"), avoiding "falls -19%".
            f"{abs(br[k]['reduction_pct']):.0f}%",
            f"Projected 3-year {k.replace('_', ' ')} reduction, as a positive % (base)",
            "business_case",
        )
        add(
            f"br.{k}_end",
            br[k]["end"],
            money(br[k]["end"], 1),
            f"Projected year-3 {k.replace('_', ' ')} (base)",
            "business_case",
        )
    add(
        "br.inv_days",
        br["inventory"]["days_today"],
        f"{br['inventory']['days_today']:.0f} days",
        f"{client_short(rfp)} inventory cover at cost (derived from RFP)",
        "business_case",
        ["DB-10"],
    )

    for e in ev.items.values():
        if e.value is None and e.low is None:
            continue
        add(
            f"ev.{e.id}",
            e.value if e.value is not None else [e.low, e.high],
            ev_display(e),
            f"{e.claim} [{e.short_cite()}]",
            "evidence",
            [e.id],
        )
    if rfp.region:  # computed Hijri/Ramadan facts (seasonality.py); only for region-focused RFPs
        from .seasonality import seasonality_facts

        for sf in seasonality_facts():
            add(sf["key"], sf["value"], sf["display"], sf["description"], "config", ["seasonality.py"])
    return F


def render_text(text: str, facts: dict[str, Fact]) -> tuple[str, list[str], list[str]]:
    """Substitute placeholders. Returns (rendered, used_keys, unknown_keys)."""
    used, unknown = [], []

    def sub(m):
        k = m.group(1)
        if k in facts:
            used.append(k)
            return facts[k].display
        unknown.append(k)
        return f"[?{k}]"

    return PLACEHOLDER.sub(sub, text or ""), used, unknown


def facts_table(facts: dict[str, Fact], prefixes: tuple[str, ...] | None = None) -> str:
    rows = [
        f"{f.key} = {f.display}  -- {f.description}"
        for f in facts.values()
        if prefixes is None or f.key.startswith(prefixes)
    ]
    return "\n".join(rows)
