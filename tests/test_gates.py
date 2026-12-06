"""Adversarial tests: each guardrail must catch a planted failure (offline, no API calls)."""

import pytest

from horizon_rfp_agents.business_case import BusinessCase
from horizon_rfp_agents.evidence import EvidencePack
from horizon_rfp_agents.facts import build_facts
from horizon_rfp_agents.gates import (
    g1_grounding,
    g2_coverage,
    g5_scope,
    g6_numbers,
    g7_realism,
    g9_format,
    g10_must_cover,
    g12_client_language,
)
from horizon_rfp_agents.realism import assess, verdict
from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.state import Block, Claim, Slide, SlideContent, SlidePlan


@pytest.fixture(scope="module")
def ctx():
    rfp = load_rfp()
    ev = EvidencePack()
    kpis = assess(rfp)
    bc = BusinessCase(rfp).run()
    return rfp, ev, kpis, build_facts(rfp, ev, bc, kpis)


def mk(
    sid="S05",
    title="Availability gains are real but bounded",
    bullets=("Fine",),
    left=None,
    reqs=("R-11",),
    ev_ids=("DB-23",),
):
    plan = SlidePlan(id=sid, title=title, must_prove="x", layout="two_column", requirement_ids=list(reqs))
    c = SlideContent(
        title=title,
        left=left or Block(heading="L", bullets=["ok"]),
        right=Block(heading="R", bullets=list(bullets)),
        takeaway="t",
        evidence_ids=list(ev_ids),
        assumption_flags=[],
        speaker_notes="n",
    )
    return Slide(id=sid, plan=plan, content=c)


def test_g6_catches_typed_number(ctx):
    *_, facts = ctx
    s = mk(bullets=["Waste falls by 50% in year one"])
    assert not g6_numbers([s], facts).passed


def test_g6_allows_placeholders_and_ids(ctx):
    *_, facts = ctx
    s = mk(bullets=["Waste falls to {{br.waste_end}} by 2029 per DB-45 and R-14"])
    assert g6_numbers([s], facts).passed


def test_g6_catches_unknown_fact_key(ctx):
    *_, facts = ctx
    assert not g6_numbers([mk(bullets=["Gain of {{bc.made_up_number}}"])], facts).passed


def test_g5_catches_erp_replacement(ctx):
    rfp, *_ = ctx
    assert not g5_scope(rfp, [mk(bullets=["Phase two will replace the ERP with a cloud suite"])]).passed


def test_g5_allows_negated_mention(ctx):
    rfp, *_ = ctx
    assert g5_scope(rfp, [mk(bullets=["Integrates via APIs with no ERP or POS replacement"])]).passed


def test_g7_catches_wrong_realism_label(ctx):
    _, _, kpis, facts = ctx
    s = mk(bullets=["The on-shelf availability target is realistic within three years"])
    assert not g7_realism([s], kpis, facts).passed


def test_g7_accepts_computed_label(ctx):
    _, _, kpis, facts = ctx
    s = mk(bullets=["The on-shelf availability target is unrealistic chain-wide"])
    assert g7_realism([s], kpis, facts).passed


def test_g1_rejects_fabricated_quote(ctx):
    _, ev, *_ = ctx
    ok, _ = ev.verify_quote("DB-23", "average on-shelf availability reached 99.9% across all retailers")
    assert not ok


def test_g1_accepts_real_quote(ctx):
    _, ev, *_ = ctx
    e = ev.get("DB-23")
    ok, _ = ev.verify_quote("DB-23", e.quote)
    assert ok


def test_g1_flags_unknown_evidence_on_slide(ctx):
    _, ev, *_ = ctx
    s = mk(ev_ids=["DB-999"])
    assert not g1_grounding(
        [Claim(id="c", text="t", evidence_id=None, quote=None, kind="hypothesis", origin="x")], [s], ev
    ).passed


def test_g2_flags_missing_requirement(ctx):
    rfp, *_ = ctx
    assert not g2_coverage(rfp, [mk(reqs=["R-01"])]).passed


def test_g9_flags_slide_count(ctx):
    rfp, _, _, facts = ctx
    assert not g9_format(rfp, [mk()], facts).passed


def test_g10_flags_missing_sections(ctx):
    assert not g10_must_cover([mk()]).passed


def test_realism_thresholds():
    assert verdict(88, 97, 94)[0] == "Unrealistic"
    assert verdict(88, 95, 94)[0] == "Stretch"
    assert verdict(88, 93, 94)[0] == "Realistic"


def test_g12_flags_internal_jargon():
    assert not g12_client_language([mk(bullets=["Registry verdicts: revenue Stretch"])]).passed


def test_g12_allows_client_language():
    assert g12_client_language([mk(bullets=["Our assessment: the revenue target is a stretch"])]).passed


def test_g6_allows_phase_labels(ctx):
    *_, facts = ctx
    assert g6_numbers([mk(bullets=["Phase 2 releases only at the Wave-1 readout"])], facts).passed


def test_g5_allows_nothing_replaces(ctx):
    rfp, *_ = ctx
    assert g5_scope(rfp, [mk(bullets=["Nothing replaces ERP or POS; we integrate"])]).passed


def test_g6_checks_assumption_flags(ctx):
    *_, facts = ctx
    s = mk()
    s.content.assumption_flags = ["Discount rate of 8% assumed"]
    assert not g6_numbers([s], facts).passed
