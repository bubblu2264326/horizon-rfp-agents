"""Method & case libraries: schema, unique ids, citations, and consistency with the evidence pack."""

from __future__ import annotations

import yaml

from horizon_rfp_agents.config import DATA
from horizon_rfp_agents.knowledge.methods import load_library

LIB = load_library(DATA / "knowledge")
EVIDENCE = {e["id"]: e for e in yaml.safe_load((DATA / "evidence" / "evidence.yaml").read_text())}
REQUIRED = {"pyramid", "mece_issue_tree", "day1_hypothesis", "zelazny_charts", "knaflic", "duarte", "rumelt_kernel",
            "conn_mclean_7_steps", "bullwhip", "grocery_fundamentals", "storyboard_tests"}  # fmt: skip
TARGETS = {"deck", "storyline", "slide", "chart", "issue_tree", "hypothesis", "strategy", "kpi", "business_case",
           "diagnostic", "proposal"}  # fmt: skip


def test_required_methods_present_with_sources():
    assert REQUIRED <= {m.id for m in LIB.methods}
    for m in LIB.methods:
        assert m.sources and m.rules and m.summary, m.id
        assert all(s.cite for s in m.sources)


def test_rules_are_checkable_and_unique():
    ids = [r.id for r in LIB.rules]
    assert len(ids) == len(set(ids))
    for r in LIB.rules:
        assert r.applies_to in TARGETS, r.id
        assert len(r.rule.split()) >= 6, r.id
        assert r.method_id


def test_verified_rules_rest_on_a_verified_source():
    for m in LIB.methods:
        if any(r.verified for r in m.rules):
            assert any(s.verified for s in m.sources), m.id
    assert any(not r.verified for r in LIB.rules), "book-only rules must be marked unverified"


def test_rule_and_case_evidence_ids_exist_and_reliability_matches():
    for r in LIB.rules:
        assert set(r.evidence_ids) <= set(EVIDENCE), r.id
    for c in LIB.cases:
        assert c.evidence_ids and set(c.evidence_ids) <= set(EVIDENCE), c.id
        worst = max(EVIDENCE[e]["reliability"] for e in c.evidence_ids)
        best = min(EVIDENCE[e]["reliability"] for e in c.evidence_ids)
        assert best <= c.reliability <= worst, c.id


def test_queries():
    assert {r.id for r in LIB.find_rules(method="bullwhip")} >= {"BW-01", "BW-02"}
    code_kpi = LIB.find_rules(applies_to="kpi", check="code")
    assert code_kpi and all(r.check == "code" and r.applies_to == "kpi" for r in code_kpi)
    assert LIB.find_methods(category="storyline")
    assert [m.id for m in LIB.find_methods("Rumelt")] == ["rumelt_kernel"]
    assert all("waste" in c.levers for c in LIB.find_cases(lever="waste"))
    assert all(c.reliability in "AB" for c in LIB.find_cases(min_reliability="B"))
    assert "[PYR-02]" in LIB.checklist("storyline", check="llm")
