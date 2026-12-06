"""G13 claim strength: wording certainty must not exceed what the evidence grade / verdict allows."""

from conftest import good_slides
from horizon_rfp_agents.quality.claim_strength import A, F, H, M, classify, g13_claim_strength, is_outcome


def _with_bullet(text: str, evidence_ids=None):
    s = good_slides()[5]  # S06, cites DB-45 (grade B)
    s.content.right.bullets = [text, "Fresh needs a responsive chain while ambient can run for efficiency"]
    if evidence_ids is not None:
        s.content.evidence_ids = evidence_ids
    return s


def _gate(world, text, evidence_ids=None, levels=None):
    return g13_claim_strength([_with_bullet(text, evidence_ids)], world.facts, world.kpis, world.ev, levels)


def test_lexicon_levels():
    assert classify("Waste could fall by a third").level == H
    assert classify("Waste is expected to fall").level == M
    assert classify("Waste will fall").level == F
    assert classify("The programme cuts waste").level == F  # bare present tense asserts it
    assert classify("We guarantee lower waste").level == A
    assert classify("This will eliminate stockouts").level == A


def test_actions_are_not_outcomes():
    assert not is_outcome("We will run the pilot in two regions with control stores")
    assert is_outcome("The pilot will cut waste in fresh")


def test_good_deck_passes(world, slides):
    g = g13_claim_strength(slides, world.facts, world.kpis, world.ev)
    assert g.passed, g.issues


def test_projection_cannot_be_promised(world):
    g = _gate(world, "The programme will deliver {{bc.runrate_y3}} of recurring profit a year")
    assert not g.passed
    assert g.issues[0]["allowed"] == "moderate" and "projection" in g.issues[0]["problem"]


def test_projection_with_calibrated_wording_passes(world):
    assert _gate(world, "Our base case models {{bc.runrate_y3}} a year, expected to grow as stores join").passed


def test_unrealistic_target_cannot_be_promised(world):
    g = _gate(world, "We will lift on-shelf availability to the {{kpi.osa.target}} target")
    assert not g.passed and g.issues[0]["allowed"] == "hedged"


def test_stretch_target_allows_moderate_not_firm(world):
    assert not _gate(world, "Waste will reach the {{kpi.waste.target}} target").passed
    assert _gate(world, "Waste is expected to approach the {{kpi.waste.target}} target").passed


def test_saying_a_target_will_be_missed_is_not_a_promise(world):
    assert _gate(world, "Our base case models gross margin reaching {{br.gm_end}}, short of the target").passed


def test_grade_d_evidence_must_be_hedged(world):
    firm = _gate(world, "AI ordering cuts waste by {{ev.DB-67}}", evidence_ids=["DB-67"])
    assert not firm.passed and firm.issues[0]["allowed"] == "hedged"
    assert _gate(world, "A vendor claims AI ordering could cut waste by {{ev.DB-67}}", evidence_ids=["DB-67"]).passed


def test_grade_c_evidence_needs_attribution(world):
    assert not _gate(world, "AI forecasting raises accuracy by {{ev.DB-42}}", evidence_ids=["DB-42"]).passed
    assert _gate(world, "One study reports forecasting gains of {{ev.DB-42}}", evidence_ids=["DB-42"]).passed


def test_grade_a_or_b_supports_firm_but_never_absolute(world):
    assert _gate(world, "Store ordering explains {{ev.DB-20}} of stockouts and fixing it cuts them").passed
    g = _gate(world, "Fixing store ordering will eliminate {{ev.DB-20}} of stockouts")
    assert not g.passed and g.issues[0]["wording"] == "absolute"


def test_llm_classifier_can_only_make_it_stricter(world):
    text = "Waste is expected to fall to {{br.waste_end}}"
    assert _gate(world, text).passed
    assert not _gate(world, text, levels={"S06.right.bullet1": F}).passed  # LLM says the wording is firm
    assert _gate(world, text, levels={"S06.right.bullet1": H}).passed  # cannot relax the lexicon
