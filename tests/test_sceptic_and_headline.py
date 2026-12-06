"""G15 sceptic recomputation, the computed headline and the lever lock."""

from horizon_rfp_agents.quality.sceptic import _close, display_matches, g15_sceptic, recompute
from horizon_rfp_agents.quality.stability_inputs import (
    MAX_WORDS,
    choose_levers,
    headline_ok,
    headline_template,
)
from horizon_rfp_agents.quality.text import words
from horizon_rfp_agents.state import Lever, Workstream


def test_registry_matches_independent_rederivation(world):
    R = recompute(world.rfp, world.bc, world.kpis, world.ev)
    assert len(R) > 120
    bad = [k for k in R if k in world.facts and not _close(world.facts[k].value, R[k]())]
    assert bad == []
    assert all(display_matches(f, world.facts) for f in world.facts.values())


def test_good_deck_passes(world, slides):
    g = g15_sceptic(slides, world.facts, world.rfp, world.bc, world.kpis, world.ev)
    assert g.passed, g.issues
    assert "re-derived" in g.details


def test_tampered_value_is_caught(world, slides):
    facts = dict(world.facts)
    facts["bc.cost_total"] = facts["bc.cost_total"].model_copy(update={"value": 4.0, "display": "$4.00M"})
    g = g15_sceptic(slides, facts, world.rfp, world.bc, world.kpis, world.ev)
    assert not g.passed and any(i["fact"] == "bc.cost_total" and i["severity"] == "blocker" for i in g.issues)


def test_display_that_disagrees_with_value_is_caught(world, slides):
    facts = dict(world.facts)
    facts["bc.headroom"] = facts["bc.headroom"].model_copy(update={"display": "$9.99M"})
    g = g15_sceptic(slides, facts, world.rfp, world.bc, world.kpis, world.ev)
    assert any(i.get("fact") == "bc.headroom" and "displays" in i["problem"] for i in g.issues)


def test_wrong_number_in_speaker_notes_is_caught(world, slides):
    slides[9].content.speaker_notes = "Remember the programme costs 17.3 million in total."
    g = g15_sceptic(slides, world.facts, world.rfp, world.bc, world.kpis, world.ev)
    assert not g.passed and any(i["where"] == "notes" for i in g.issues)


def test_verdict_is_recomputed_not_copied(world, slides):
    facts = dict(world.facts)
    facts["real.osa.verdict"] = facts["real.osa.verdict"].model_copy(
        update={"value": "Realistic", "display": "Realistic"}
    )
    slides[4].content.right.bullets[0] = "On-shelf availability is {{real.osa.verdict}} in our assessment"
    g = g15_sceptic(slides, facts, world.rfp, world.bc, world.kpis, world.ev)
    assert any(i.get("fact") == "real.osa.verdict" for i in g.issues)


# --------------------------------------------------------------------------- headline


def test_headline_is_computed_and_short(world):
    t, must = headline_template(world.kpis, world.facts)
    assert "{{bc.g0_y1}}" in t and "three of your eight targets" in t
    assert {"gross margin", "forecast accuracy", "on-shelf availability", "not achievable"} <= set(must)
    assert len(words(t)) <= MAX_WORDS
    assert headline_ok(t, t, must)[0]


def test_headline_follows_the_verdicts(world):
    kpis = [k.model_copy(update={"verdict": "Realistic"}) for k in world.kpis]
    t, _must = headline_template(kpis, world.facts)
    assert "all eight of your targets are realistic" in t


def test_polish_must_keep_every_key_fact(world):
    t, must = headline_template(world.kpis, world.facts)
    assert not headline_ok(t.replace("{{bc.g0_y1}} ", ""), t, must)[0]  # dropped the ask amount
    assert not headline_ok(t.replace("{{bc.payback_cash}}", "within 9 months"), t, must)[0]  # typed a number
    assert not headline_ok(t.replace("gross margin, ", ""), t, must)[0]  # dropped an unrealistic KPI
    assert not headline_ok(t.replace("three of", "several of"), t, must)[0]  # dropped the count
    polished = t.replace("Fund a", "Approve a").replace(" now:", " today:")
    assert headline_ok(polished, t, must)[0]


# --------------------------------------------------------------------------- lever lock


def _ws(pillar, levers):
    return Workstream(pillar=pillar, requirement_ids=[], summary="s", levers=levers, data_gaps=[])


def _lv(i, cat, ttv="6-18 months", mat="medium"):
    return Lever(
        id=i,
        name=f"lever {i}",
        description="d",
        kpi_ids=[],
        business_case_lever=cat,
        time_to_value=ttv,
        data_maturity_needed=mat,
        support=[],
    )


def test_lever_choice_is_deterministic_and_ordered_by_value(world):
    research = {
        "workstreams": [
            _ws(
                "A",
                [
                    _lv("LV-A-2", "waste", "18-36 months"),
                    _lv("LV-A-1", "waste", "0-6 months", "high"),
                    _lv("LV-A-3", "waste", "0-6 months", "low"),
                ],
            ),
            _ws("B", [_lv("LV-B-1", "lost_sales"), _lv("LV-B-2", None, "0-6 months")]),
            _ws(
                "C",
                [_lv("LV-C-1", "inventory"), _lv("LV-C-2", None, "18-36 months"), _lv("LV-C-3", None, "6-18 months")],
            ),
        ]
    }
    a = choose_levers(research, world.bc)
    research["workstreams"].reverse()
    b = choose_levers(research, world.bc)
    assert [x.id for x in a] == [x.id for x in b]  # input order does not matter
    by_cat = {x.category: x.id for x in a if x.category != "enabler"}
    assert by_cat["waste"] == "LV-A-3"  # earliest time to value, then lowest data maturity
    flows = world.bc["scenarios"]["base"]["lever_flows"]
    expected = sorted(
        ["waste", "lost_sales", "inventory"],
        key=lambda c: -{"waste": flows["L1"][-1], "lost_sales": flows["L2"][-1], "inventory": flows["L3H"][-1]}[c],
    )
    assert [x.category for x in a if x.category != "enabler"] == expected
    assert [x.id for x in a if x.category == "enabler"] == ["LV-B-2", "LV-C-3"]
