"""Deterministic business-case engine (no LLM).

Implements research/09 §9: value-driver tree with one node per dollar, ramped benefits,
working capital kept out of EBIT, cost cap with disclosed descoping (never silent clipping),
NPV / IRR / payback on two labelled bases (cash incl. inventory release, and P&L only),
scenarios, tornado, switching value and KPI bridges.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .config import DATA
from .state import RFP

YEARS = 3


@dataclass
class Inputs:
    cfg: dict[str, Any]
    assumptions: dict[str, dict[str, Any]]
    levers: list[dict[str, Any]]
    costs: list[dict[str, Any]]
    scenarios: dict[str, dict[str, Any]]


def load_inputs(path: Path | None = None) -> Inputs:
    d = yaml.safe_load((path or DATA / "assumptions" / "business_case.yaml").read_text())
    return Inputs(d["config"], {a["id"]: a for a in d["assumptions"]}, d["levers"], d["costs"], d["scenarios"])


# --------------------------------------------------------------------------- finance helpers


def npv(flows: list[float], r: float) -> float:
    """End-of-year convention: year-1 flow discounted one period."""
    return sum(f / (1 + r) ** (i + 1) for i, f in enumerate(flows))


def irr(flows: list[float]) -> float | None:
    """Bisection IRR; None when there is no sign change (undefined)."""
    lo, hi = -0.99, 10.0

    def g(x: float) -> float:
        return sum(f / (1 + x) ** (i + 1) for i, f in enumerate(flows))

    if g(lo) * g(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if g(lo) * g(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return round(mid, 4)


def payback(flows: list[float]) -> float | None:
    """Years until cumulative net cash turns non-negative (linear within the year)."""
    cum = 0.0
    for i, f in enumerate(flows):
        if cum + f >= 0:
            return round(i + (-cum / f if f > 0 else 0.0), 2)
        cum += f
    return None


# --------------------------------------------------------------------------- engine


class BusinessCase:
    def __init__(self, rfp: RFP, inputs: Inputs | None = None):
        self.rfp = rfp
        self.inp = inputs or load_inputs()
        k = {x.id: x for x in rfp.kpis}
        self.baseline = {
            "waste": k["K-WASTE"].today,
            "lost_sales": k["K-LOST"].today,
            "inventory": k["K-INV"].today,
            "revenue": k["K-REV"].today,
            "gm_pct": k["K-GM"].today,
        }
        cap = next((c for c in rfp.constraints if c.kind == "budget_cap"), None)
        self.cap = float(cap.params.get("cap_usd_m", 8.0)) if cap else float("inf")
        ttv = next((c for c in rfp.constraints if c.kind == "time_to_value"), None)
        self.ttv_months = int(ttv.params.get("months", 6)) if ttv else 99
        self.cost_scale = self._cost_scale()

    def _cost_scale(self) -> float:
        """How big the client is against the client the cost lines were sized for (config.cost_reference).

        Cost lines are priced for a 150-store, $500M grocer. A smaller or larger client gets the same line items,
        scaled by the mean of its store and revenue ratios (clamped to 0.35-2.0). Exactly 1.0 for the reference
        client, so the shipped brief's business case, and every prompt built from it, is unchanged."""
        ref = self.inp.cfg.get("cost_reference") or {}
        ratios = []
        stores = (self.rfp.profile or {}).get("stores")
        if ref.get("stores") and stores:
            ratios.append(float(stores) / float(ref["stores"]))
        if ref.get("revenue_usd_m") and self.baseline.get("revenue"):
            ratios.append(float(self.baseline["revenue"]) / float(ref["revenue_usd_m"]))
        if not ratios:
            return 1.0
        f = sum(ratios) / len(ratios)
        return 1.0 if abs(f - 1.0) < 1e-9 else min(2.0, max(0.35, f))

    # volume-driven lines scale with size; platform and integration lines are partly fixed (square-root scaling)
    SIZE_LINEAR = ("saas", "app", "change", "cloud_llm")
    SIZE_SQRT = ("data", "si", "internal_fte")

    def _size(self, category: str) -> float:
        if self.cost_scale == 1.0:
            return 1.0
        if category in self.SIZE_LINEAR:
            return self.cost_scale
        if category in self.SIZE_SQRT:
            return math.sqrt(self.cost_scale)
        return 1.0

    # ----- benefits
    def _val(self, aid: str, pick: str, overrides: dict[str, float]) -> float:
        if aid in overrides:
            return overrides[aid]
        return float(self.inp.assumptions[aid][pick])

    def steady_state(self, lever: dict, pick: str, ov: dict[str, float]) -> float:
        f, c, inp = lever["formula"], lever["confidence_factor"], lever["inputs"]
        if f == "enabler":
            return 0.0
        if f == "waste_reduction":
            return self.baseline["waste"] * self._val(inp["rate"], pick, ov) * c
        if f == "lost_sales_margin":
            return self.baseline["lost_sales"] * self._val(inp["rate"], pick, ov) * self._val(inp["cm"], pick, ov) * c
        if f in ("inventory_release", "holding_cost_noncapital"):
            release = self.baseline["inventory"] * self._val(inp["rate"], pick, ov) * c
            return release if f == "inventory_release" else release * self.inp.cfg["holding_cost_noncapital"]
        if f == "labour_bankable":
            return self._val(inp["amount"], pick, ov)
        raise ValueError(f"unknown formula {f}")

    def lever_flows(self, pick: str, ov: dict[str, float]) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        for lv in self.inp.levers:
            ss = self.steady_state(lv, pick, ov)
            ramp = lv["ramp"]
            if lv["formula"] == "inventory_release":  # one-off: increments of cumulative ramp
                out[lv["id"]] = [ss * (ramp[i] - (ramp[i - 1] if i else 0.0)) for i in range(YEARS)]
            elif lv["formula"] == "holding_cost_noncapital":  # average of opening/closing release in year
                out[lv["id"]] = [ss * ((ramp[i - 1] if i else 0.0) + ramp[i]) / 2 for i in range(YEARS)]
            else:
                out[lv["id"]] = [ss * ramp[i] for i in range(YEARS)]
        return out

    # ----- costs
    SCALABLE = ("saas", "change", "app", "data")  # rollout-driven costs that shrink with fewer stores

    def cost_lines(
        self, mult: float, drop: set[str] = frozenset(), scope: float = 1.0
    ) -> tuple[list[dict], list[float]]:
        lines = []
        for c in self.inp.costs:
            if c["id"] in drop:
                continue
            size = self._size(c["category"])
            by = [
                v * mult * (scope if (i > 0 and c["category"] in self.SCALABLE) else 1.0) * size
                for i, v in enumerate(c["by_year"])
            ]
            line = {**c, "by_year_scn": by}
            if size != 1.0:
                line["note"] = f"{c['note']}; scaled x{size:.2f} to the client's size (stores and revenue vs reference)"
            lines.append(line)
        sub = [sum(line["by_year_scn"][i] for line in lines) for i in range(YEARS)]
        cont = [s * self.inp.cfg["contingency_pct"] for s in sub]
        lines.append(
            {
                "id": "CO-CONT",
                "name": f"Contingency ({self.inp.cfg['contingency_pct']:.0%})",
                "category": "contingency",
                "by_year_scn": cont,
                "gate": "G0",
                "discretionary": False,
                "evidence_ids": [],
                "note": "Risk allowance on all lines",
            }
        )
        return lines, [sub[i] + cont[i] for i in range(YEARS)]

    def costs_within_cap(self, mult: float) -> tuple[list[dict], list[float], list[str], bool, float]:
        """Fit spend under the cap, never silently:
        1) drop discretionary lines; 2) shrink the year-2/3 rollout footprint (scope < 1), which the caller
        applies to benefits too. Returns (lines, totals, dropped, breach, scope)."""
        lines, tot = self.cost_lines(mult)
        dropped: list[str] = []
        scope = 1.0
        # Only descope when the plan breaches the cap; when we do, aim for a visible buffer below it rather
        # than landing exactly on the cap (no Partner signs a plan with zero headroom).
        target = self.cap * (1 - self.inp.cfg.get("descope_headroom_pct", 0.0))
        if sum(tot) > self.cap + 1e-9:
            for c in sorted((c for c in self.inp.costs if c.get("discretionary")), key=lambda c: -sum(c["by_year"])):
                dropped.append(c["id"])
                lines, tot = self.cost_lines(mult, set(dropped))
                if sum(tot) <= target + 1e-9:
                    break
            if sum(tot) > target + 1e-9:
                lo, hi = 0.0, 1.0
                for _ in range(50):
                    mid = (lo + hi) / 2
                    if sum(self.cost_lines(mult, set(dropped), mid)[1]) <= target:
                        lo = mid
                    else:
                        hi = mid
                scope = math.floor(lo * 1e4) / 1e4  # round down: rounding up could land a hair over
                if scope >= 0.3:
                    lines, tot = self.cost_lines(mult, set(dropped), scope)
                else:
                    scope = 1.0  # below 30% the programme is not credible: report a breach instead
        breach = sum(tot) > self.cap + 1e-3
        return lines, tot, dropped, breach, scope

    # ----- scenario
    def scenario(
        self, name: str, ov: dict[str, float] | None = None, rate: float | None = None, benefit_mult: float = 1.0
    ) -> dict[str, Any]:
        ov = ov or {}
        sc = self.inp.scenarios[name]
        pick, mult = sc["picks"], sc["cost_multiplier"]
        r = self.inp.cfg["discount_rate"] if rate is None else rate
        lines, cost, dropped, breach, scope = self.costs_within_cap(mult)
        flows = self.lever_flows(pick, ov)
        if scope < 1.0:  # smaller rollout footprint after the pilot year -> proportionally smaller benefits
            flows = {k: [v if i == 0 else v * scope for i, v in enumerate(f)] for k, f in flows.items()}
        levers = {lv["id"]: lv for lv in self.inp.levers}
        in_pl = [k for k, lv in levers.items() if lv["recurring"] and lv["cash_releasing"] and lv["node"] != "enabler"]
        pl = [benefit_mult * sum(flows[k][i] for k in in_pl) for i in range(YEARS)]
        cash = [
            benefit_mult * sum(flows[k][i] for k, lv in levers.items() if lv["node"] == "working_capital")
            for i in range(YEARS)
        ]
        net_cash = [pl[i] + cash[i] - cost[i] for i in range(YEARS)]
        net_pl = [pl[i] - cost[i] for i in range(YEARS)]
        tc = sum(cost)
        return {
            "scenario": name,
            "lever_flows": {k: [round(v, 4) for v in f] for k, f in flows.items()},
            "pl_benefit": [round(v, 4) for v in pl],
            "wc_cash": [round(v, 4) for v in cash],
            "cost": [round(v, 4) for v in cost],
            "cost_lines": [
                {
                    "id": line["id"],
                    "name": line["name"],
                    "category": line["category"],
                    "gate": line["gate"],
                    "by_year": [round(v, 4) for v in line["by_year_scn"]],
                    "evidence_ids": line["evidence_ids"],
                    "note": line["note"],
                }
                for line in lines
            ],
            "cost_total": round(tc, 4),
            "descoped": dropped,
            "rollout_scope": scope,
            "cap_breach": breach,
            "net_cash": [round(v, 4) for v in net_cash],
            "net_pl": [round(v, 4) for v in net_pl],
            "npv_cash": round(npv(net_cash, r), 4),
            "npv_pl": round(npv(net_pl, r), 4),
            "irr_cash": irr(net_cash),
            "irr_pl": irr(net_pl),
            "payback_cash_yrs": payback(net_cash),
            "payback_pl_yrs": payback(net_pl),
            "roi_cash": {
                "value": round((sum(pl) + sum(cash) - tc) / tc, 4),
                "basis": "cash",
                "horizon": f"{YEARS}y",
                "includes_wc": True,
            },
            "roi_pl": {
                "value": round((sum(pl) - tc) / tc, 4),
                "basis": "pl",
                "horizon": f"{YEARS}y",
                "includes_wc": False,
            },
            "runrate_y3": round(pl[-1], 4),
            "pl_total": round(sum(pl), 4),
            "wc_total": round(sum(cash), 4),
            "discount_rate": r,
        }

    # ----- sensitivity
    def tornado(self) -> list[dict[str, Any]]:
        base = self.scenario("base")
        rows = []
        for aid, a in self.inp.assumptions.items():
            if a["low"] == a["high"]:
                continue
            lo = self.scenario("base", {aid: a["low"]})
            hi = self.scenario("base", {aid: a["high"]})
            rows.append(
                {
                    "assumption": aid,
                    "name": a["name"],
                    "low": a["low"],
                    "high": a["high"],
                    "npv_cash_low": round(lo["npv_cash"] - base["npv_cash"], 3),
                    "npv_cash_high": round(hi["npv_cash"] - base["npv_cash"], 3),
                    "npv_pl_low": round(lo["npv_pl"] - base["npv_pl"], 3),
                    "npv_pl_high": round(hi["npv_pl"] - base["npv_pl"], 3),
                }
            )
        return sorted(rows, key=lambda r: -abs(r["npv_cash_high"] - r["npv_cash_low"]))

    def switching_value(self, metric: str = "npv_pl") -> float | None:
        """Uniform benefit shortfall at which `metric` hits zero (e.g. 0.13 = benefits 13% below base)."""
        f = lambda m: self.scenario("base", benefit_mult=m)[metric]
        if f(1.0) <= 0:
            return 0.0
        lo, hi = 0.0, 1.0
        if f(lo) > 0:
            return None
        for _ in range(60):
            mid = (lo + hi) / 2
            if f(mid) > 0:
                hi = mid
            else:
                lo = mid
        return round(1 - hi, 4)

    # ----- bridges (year-3 view vs RFP targets)
    def bridges(self, sc: dict[str, Any]) -> dict[str, Any]:
        k = {x.id: x for x in self.rfp.kpis}
        a = self.inp.assumptions
        g_lo, g_hi = self.inp.cfg["market_growth_low"], self.inp.cfg["market_growth_high"]
        g = (g_lo + g_hi) / 2
        rev0 = self.baseline["revenue"]
        market = rev0 * ((1 + g) ** YEARS - 1)
        lv = {x["id"]: x for x in self.inp.levers}
        pick = self.inp.scenarios[sc["scenario"]]["picks"]
        recovered_rev = (
            self.baseline["lost_sales"]
            * float(a["A-LOST"][pick])
            * lv["L2"]["confidence_factor"]
            * lv["L2"]["ramp"][-1]
            * sc.get("rollout_scope", 1.0)
        )
        rev3 = rev0 + market + recovered_rev
        waste_saving = sc["lever_flows"]["L1"][-1]
        gm_pct3 = (rev3 * self.baseline["gm_pct"] / 100 + waste_saving) / rev3 * 100
        inv_release = sum(sc["lever_flows"]["L3"])
        waste3 = self.baseline["waste"] - waste_saving
        lost3 = self.baseline["lost_sales"] - recovered_rev
        inv3 = self.baseline["inventory"] - inv_release
        return {
            "revenue": {
                "start": rev0,
                "market_growth_deadweight": round(market, 3),
                "lost_sales_recovered": round(recovered_rev, 3),
                "end": round(rev3, 3),
                "target": k["K-REV"].target,
                "gap": round(k["K-REV"].target - rev3, 3),
            },
            "gm_pct": {
                "start": self.baseline["gm_pct"],
                "waste_reduction_pts": round(gm_pct3 - self.baseline["gm_pct"], 3),
                "end": round(gm_pct3, 3),
                "target": k["K-GM"].target,
                "gap_pts": round(k["K-GM"].target - gm_pct3, 3),
                "margin_dollars_needed_at_target": round(
                    (k["K-GM"].target - self.baseline["gm_pct"]) / 100 * k["K-REV"].target, 3
                ),
            },
            "waste": {
                "start": self.baseline["waste"],
                "end": round(waste3, 3),
                "target": k["K-WASTE"].target,
                "reduction_pct": round(waste_saving / self.baseline["waste"] * 100, 1),
            },
            "lost_sales": {
                "start": self.baseline["lost_sales"],
                "end": round(lost3, 3),
                "target": k["K-LOST"].target,
                "reduction_pct": round(recovered_rev / self.baseline["lost_sales"] * 100, 1),
            },
            "inventory": {
                "start": self.baseline["inventory"],
                "end": round(inv3, 3),
                "target": k["K-INV"].target,
                "reduction_pct": round(inv_release / self.baseline["inventory"] * 100, 1),
                "days_today": round(self.baseline["inventory"] / (rev0 * (1 - self.baseline["gm_pct"] / 100)) * 365, 1),
            },
        }

    def run(self) -> dict[str, Any]:
        scen = {n: self.scenario(n) for n in self.inp.scenarios}
        base = scen["base"]
        alt = {
            str(r): {
                "npv_cash": self.scenario("base", rate=r)["npv_cash"],
                "npv_pl": self.scenario("base", rate=r)["npv_pl"],
            }
            for r in self.inp.cfg["alt_rates"]
        }
        early = [
            lv
            for lv in self.inp.levers
            if lv["node"] != "enabler" and lv["cash_releasing"] and lv["first_measurable_month"] <= self.ttv_months
        ]
        out_scale = {"cost_scale": round(self.cost_scale, 4)} if self.cost_scale != 1.0 else {}
        return {
            **out_scale,
            "cap_usd_m": self.cap,
            "time_to_value_months": self.ttv_months,
            "scenarios": scen,
            "alt_discount_rates": alt,
            "tornado": self.tornado(),
            "switching_value_pl": self.switching_value("npv_pl"),
            "switching_value_cash": self.switching_value("npv_cash"),
            "bridges": self.bridges(base),
            "early_levers": [
                {
                    "id": lv["id"],
                    "name": lv["name"],
                    "month": lv["first_measurable_month"],
                    "measurement": lv["measurement"],
                }
                for lv in early
            ],
            "levers": [
                {
                    k: lv[k]
                    for k in (
                        "id",
                        "name",
                        "node",
                        "pnl_line",
                        "recurring",
                        "valuation_basis",
                        "confidence_factor",
                        "first_measurable_month",
                        "cash_releasing",
                    )
                }
                for lv in self.inp.levers
            ],
            "assumptions": list(self.inp.assumptions.values()),
        }


# --------------------------------------------------------------------------- invariants (used by gate G3/G4)


def check_invariants(bc: BusinessCase, out: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    levers = bc.inp.levers
    for name, sc in out["scenarios"].items():
        if sc["cap_breach"]:
            errs.append(f"[{name}] cost {sc['cost_total']:.2f} exceeds cap {bc.cap} even after descoping")
        if (
            abs(
                sum(
                    sum(v)
                    for k, v in sc["lever_flows"].items()
                    if next(lev for lev in levers if lev["id"] == k)["recurring"]
                    and next(lev for lev in levers if lev["id"] == k)["cash_releasing"]
                )
                - sc["pl_total"]
            )
            > 1e-3
        ):
            errs.append(f"[{name}] lever-years do not sum to P&L total")
        if abs(sum(l_["by_year"][i] for l_ in sc["cost_lines"] for i in range(YEARS)) - sc["cost_total"]) > 1e-3:
            errs.append(f"[{name}] cost lines do not sum to total")
    s = out["scenarios"]
    if not (s["low"]["npv_cash"] <= s["base"]["npv_cash"] <= s["high"]["npv_cash"]):
        errs.append("scenario ordering violated (NPV low <= base <= high)")
    nodes: dict[tuple, list[str]] = {}
    for lv in levers:
        if lv["node"] == "enabler":
            if bc.steady_state(lv, "high", {}) != 0:
                errs.append(f"enabler {lv['id']} carries value")
            continue
        nodes.setdefault((lv["node"], lv["pnl_line"]), []).append(lv["id"])
        if lv["node"] == "revenue" and lv["valuation_basis"] != "contribution_margin":
            errs.append(f"{lv['id']} revenue lever not valued at contribution margin")
        if lv["node"] == "working_capital" and lv["recurring"]:
            errs.append(f"{lv['id']} working capital marked recurring (would enter EBIT)")
        r = lv["ramp"]
        if any(not (0 <= r[i] <= (r[i + 1] if i + 1 < len(r) else 1) <= 1) for i in range(len(r))):
            errs.append(f"{lv['id']} ramp not monotonic in [0,1]")
    for node, ids in nodes.items():
        if len(ids) > 1:
            errs.append(f"one-node rule violated: {ids} share {node}")
    if bc.inp.cfg["holding_cost_noncapital"] > 0.10:
        errs.append("holding-cost rate looks like it includes cost of capital (double count with NPV)")
    ceilings = {
        "L1": bc.baseline["waste"] * 0.5,
        "L2": bc.baseline["lost_sales"] * 0.65,
        "L3": bc.baseline["inventory"] * 0.30,
    }
    for lid, ceil in ceilings.items():
        lv = next(lev for lev in levers if lev["id"] == lid)
        ss = bc.steady_state(lv, "high", {})
        if lid == "L2":
            ss = ss / bc.inp.assumptions["A-CM"]["high"]  # compare recovered revenue to the pool
        if ss > ceil + 1e-9:
            errs.append(f"{lid} steady state {ss:.2f} above benchmark ceiling {ceil:.2f}")
    if not out["early_levers"]:
        errs.append(f"no cash-releasing lever measurable within {bc.ttv_months} months")
    for a in bc.inp.assumptions.values():
        if not (a["low"] <= a["base"] <= a["high"]):
            errs.append(f"{a['id']} low/base/high out of order")
        if a["kind"] == "evidence" and not a["evidence_ids"]:
            errs.append(f"{a['id']} marked evidence but cites none")
    return errs
