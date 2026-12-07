"""Golden-value and invariant tests for the deterministic business case (research/09 §9.3)."""

import copy

import pytest

from horizon_rfp_agents.business_case import BusinessCase, check_invariants, load_inputs, npv
from horizon_rfp_agents.rfp import load_rfp


@pytest.fixture(scope="module")
def out():
    bc = BusinessCase(load_rfp())
    return bc, bc.run()


def test_golden_base_case(out):
    _, o = out
    b = o["scenarios"]["base"]
    assert round(b["cost_total"], 2) == 7.73
    assert round(b["runrate_y3"], 2) == 4.85
    assert round(b["npv_cash"], 2) == 7.63
    assert round(b["npv_pl"], 2) == 0.96


def test_invariants_hold(out):
    bc, o = out
    assert check_invariants(bc, o) == []


def test_cost_cap_every_scenario(out):
    _, o = out
    for s in o["scenarios"].values():
        assert s["cost_total"] <= o["cap_usd_m"] + 1e-9


def test_low_case_descoping_is_disclosed(out):
    _, o = out
    low = o["scenarios"]["low"]
    assert low["descoped"], "low case breaches cap before descoping, so descoping must be disclosed"


def test_working_capital_not_in_pl(out):
    _, o = out
    b = o["scenarios"]["base"]
    assert sum(b["lever_flows"]["L3"]) == pytest.approx(b["wc_total"])
    assert b["pl_total"] == pytest.approx(sum(sum(b["lever_flows"][k]) for k in ("L1", "L2", "L3H")), abs=1e-3)


def test_enablers_zero(out):
    _, o = out
    for k in ("E1", "E2", "E3"):
        assert sum(o["scenarios"]["high"]["lever_flows"][k]) == 0


def test_roi_is_labelled(out):
    _, o = out
    for s in o["scenarios"].values():
        for key in ("roi_cash", "roi_pl"):
            assert {"basis", "horizon", "includes_wc"} <= set(s[key])


def test_gm_gap_needs_margin_rate(out):
    _, o = out
    assert o["bridges"]["gm_pct"]["margin_dollars_needed_at_target"] == pytest.approx(28.75)


def test_tighter_budget_forces_descoping():
    rfp = load_rfp()
    rfp = rfp.model_copy(deep=True)
    for c in rfp.constraints:
        if c.kind == "budget_cap":
            c.params["cap_usd_m"] = 7.0
    bc = BusinessCase(rfp)
    base = bc.scenario("base")
    assert base["descoped"] or base["cap_breach"]


def test_double_count_detected():
    inp = load_inputs()
    inp2 = copy.deepcopy(inp)
    inp2.levers.append({**inp2.levers[0], "id": "L1b"})  # same node twice
    bc = BusinessCase(load_rfp(), inp2)
    assert any("one-node" in e for e in check_invariants(bc, bc.run()))


def test_npv_convention():
    assert npv([110.0], 0.10) == pytest.approx(100.0)


@pytest.mark.parametrize("cap", [6.0, 5.5, 6.5])
def test_descoped_cost_never_exceeds_cap_in_any_scenario(cap):
    """Rounding the rollout scope must never push a scenario over the cap (gate G4 has zero tolerance)."""
    rfp = load_rfp()
    budget = next(c for c in rfp.constraints if c.kind == "budget_cap")
    budget.params["cap_usd_m"] = cap
    out = BusinessCase(rfp).run()
    for name, s in out["scenarios"].items():
        assert s["cost_total"] <= cap + 1e-9, name


def _resized(stores: int, revenue: float, cap: float):
    rfp = load_rfp().model_copy(deep=True)
    rfp.profile["stores"] = stores
    next(k for k in rfp.kpis if k.id == "K-REV").today = revenue
    next(c for c in rfp.constraints if c.kind == "budget_cap").params["cap_usd_m"] = cap
    return rfp


def test_reference_client_costs_are_unscaled():
    bc = BusinessCase(load_rfp())
    assert bc.cost_scale == 1.0
    out = bc.run()
    assert "cost_scale" not in out  # the shipped brief's business case (and every prompt built on it) is unchanged
    assert all("scaled" not in ln["note"] for ln in out["scenarios"]["base"]["cost_lines"])


def test_smaller_client_gets_smaller_costs_and_fits_its_cap():
    # an 80-store, $320M grocer with a $5M cap (the Northwind brief): fixed Horizon-sized costs broke the cap
    bc = BusinessCase(_resized(80, 320.0, 5.0))
    out = bc.run()
    assert out["cost_scale"] == pytest.approx((80 / 150 + 320 / 500) / 2, abs=1e-4)
    for name, sc in out["scenarios"].items():
        assert not sc["cap_breach"], name
        assert sc["cost_total"] <= 5.0 + 1e-9, name
    lines = {ln["id"]: ln for ln in out["scenarios"]["base"]["cost_lines"]}
    assert "scaled x0.59" in lines["CO-SAAS"]["note"] and "scaled x0.77" in lines["CO-SI"]["note"]  # disclosed
    assert check_invariants(bc, out) == []  # G3 business-case invariants hold for the resized client


def test_cost_scale_is_clamped():
    assert BusinessCase(_resized(10, 20.0, 8.0)).cost_scale == 0.35
    assert BusinessCase(_resized(900, 4000.0, 30.0)).cost_scale == 2.0
