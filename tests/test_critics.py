"""Method critics: YAML checklists load, the good deck passes, each deterministic check catches a planted fault."""

import pytest

from conftest import good_ghost, good_slides
from horizon_rfp_agents.quality import critics
from horizon_rfp_agents.quality.critics import CHECKS, Ctx, load_critic, run_deterministic
from horizon_rfp_agents.state import SlidePlan

ALL = critics.METHOD_CRITICS + critics.SIGNOFF_CRITICS


def deck_ctx(world, slides=None, gt="Fund a {{bc.g0_y1}} stage-gated pilot now: the base case pays back on cash."):
    slides = slides or good_slides()
    return Ctx("deck", world.rfp, [s.plan for s in slides], gt, world.facts, world.kpis, slides)


def ghost_ctx(world, ghost=None):
    g = ghost or good_ghost()
    return Ctx("ghost", world.rfp, g.slides, g.governing_thought, world.facts, world.kpis)


def findings(cid, ctx):
    return {k: v for k, v in run_deterministic(load_critic(cid), ctx).items() if v}


def test_every_critic_loads_with_sources_and_known_checks():
    for cid in ALL:
        c = load_critic(cid)
        assert c.sources and c.items and c.role
        assert len({i.id for i in c.items}) == len(c.items)
        for i in c.items:
            assert not i.deterministic or i.check[4:] in CHECKS
    assert load_critic("ceo").gate == "G11-ceo" and load_critic("pyramid").gate == "G14-pyramid"
    # the CEO critic carries the 7-point rubric plus the overall sign-off item
    assert len(load_critic("ceo").items) == 8


@pytest.mark.parametrize("cid", ALL)
def test_good_deck_and_storyline_pass(world, cid):
    assert findings(cid, deck_ctx(world)) == {}
    assert findings(cid, ghost_ctx(world)) == {}


def test_topic_label_title_fails(world):
    s = good_slides()
    s[3].content.title = "Root causes"
    s[3].plan.title = "Root causes"
    assert "PY3" in findings("pyramid", deck_ctx(world, s))


def test_recommendation_must_be_early(world):
    s = good_slides()
    for x in s[:2]:
        x.content.title = x.plan.title = "Horizon is a grocer with many stores across the region today"
        x.content.right.bullets = ["Context only", "More context"]
        x.content.right.heading = "Context"
        if x.content.left:
            x.content.left.bullets = ["Context only", "More context"]
            x.content.left.heading = "Context"
        x.content.takeaway = "Context"
    assert "PY2" in findings("pyramid", deck_ctx(world, s))


def test_storyboard_tests_catch_missing_ask_options_and_risk(world):
    s = good_slides()
    s[12].content.title = s[12].plan.title = "Assumptions and data gaps shape the size of the prize here"
    s[12].plan.must_prove = "Assumptions and data gaps"
    s[12].content.right.bullets = ["Baselines need store data", "Supplier data is uneven"]
    s[12].content.right.heading = "Open questions"
    s[12].content.takeaway = "Data shapes the prize"
    s[6].content.title = s[6].plan.title = "The pilot integrates with existing systems first and grows by wave"
    s[6].plan.must_prove = "Integration approach"
    s[6].content.left.bullets = ["Interfaces to existing systems", "Data quality work"]
    s[6].content.right.bullets = ["Integration keeps data quality work in scope", "Waves follow the pilot"]
    s[6].content.takeaway = "Integration first"
    s[6].content.left.heading = "Approach"
    s[11].content.title = s[11].plan.title = "Control stores and triggers protect customers during the switch"
    got = findings("storyboard", deck_ctx(world, s))
    assert {"SB6", "SB7", "SB8"} <= set(got)


def test_swap_and_proportion(world):
    g = good_ghost()
    g.slides[4].title = g.slides[3].title
    for p in g.slides[5:9]:
        p.must_prove = "Background and context on the market"
    got = findings("storyboard", ghost_ctx(world, g))
    assert {"SB2", "SB4"} <= set(got)


def test_fluff_is_bad_strategy(world):
    s = good_slides()
    s[5].content.right.bullets = ["Leverage holistic synergies for a transformational journey", "Seamless robust AI"]
    assert "SK4" in findings("strategy_kernel", deck_ctx(world, s))


def test_chart_catalogue_and_exhibit_count(world):
    g = good_ghost()
    g.slides[9].chart = "benefit_waterfall"  # used twice
    g.slides[10].chart = "made_up_chart"
    assert "CC1" in findings("chart_craft", ghost_ctx(world, g))
    for p in g.slides:
        if p.layout != "title":
            p.layout, p.chart = "two_column", None
    assert "CC2" in findings("chart_craft", ghost_ctx(world, g))


def test_story_needs_contrast(world):
    g = good_ghost()
    for p in g.slides[1:13]:
        p.title = "Horizon loses sales today because of weak ordering in stores"
    assert "ST1" in findings("story", ghost_ctx(world, g))


def test_domain_checks(world):
    s = good_slides()
    for x in s:
        for b in (x.content.left, x.content.right):
            if b:
                b.bullets = ["Plain point about the proposal here", "Another plain point about it"]
        x.content.speaker_notes = "n"
        x.content.takeaway = "t"
        x.plan.must_prove = "x"
        x.content.title = x.plan.title = x.plan.title.replace(
            "Promotions, order batching and stale forecasts", "Several factors"
        )
    got = findings("domain", deck_ctx(world, s))
    assert {"DM1", "DM2", "DM3", "DM4"} <= set(got)


def test_ceo_same_ask(world):
    s = good_slides()
    s[12].content.right.bullets = ["Approve {{bc.g1_total}} for the full programme", "Name an owner"]
    s[12].content.takeaway = "Approve the programme today"
    got = findings("ceo", deck_ctx(world, s))
    assert "C7" in got and "bc.g1_total" in got["C7"][0]["problem"]


def test_procurement(world):
    g = good_ghost()
    g.slides = g.slides[:8]
    for p in g.slides:
        p.requirement_ids = ["R-01"]
    got = findings("procurement", ghost_ctx(world, g))
    assert {"PR1", "PR2", "PR3"} <= set(got)


def test_not_applicable_checks_return_none_at_ghost_stage(world):
    assert CHECKS["fluff"](ghost_ctx(world)) is None
    assert CHECKS["named_kpis"](ghost_ctx(world)) is None


def test_critic_gate_routes_deck_level_findings(world):
    s = good_slides()
    s[3].content.title = s[3].plan.title = "Root causes"
    c = load_critic("pyramid")
    res = critics.CriticResult(c, "deck", run_deterministic(c, deck_ctx(world, s)))
    g = critics.as_gate(res, 1)
    assert not g.passed and not g.blocking
    assert all(i["route"] for i in g.issues)

    from horizon_rfp_agents.agents.qa import issues_from_gates

    routed = issues_from_gates([g])
    assert routed and routed[0].check == "PY3" and routed[0].slide_id == "S04"


def test_new_plan_schema_accepts_old_shape():
    SlidePlan(id="S01", title="t", must_prove="m", layout="title", requirement_ids=[])
