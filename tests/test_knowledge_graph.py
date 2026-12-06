"""Knowledge graph: build from data + the committed submission run, queries, persistence, exports."""

from __future__ import annotations

import json

import networkx as nx
import pytest

from horizon_rfp_agents.config import RUNS
from horizon_rfp_agents.knowledge.kg import EDGE_TYPES, NODE_TYPES, KnowledgeGraph, _match_kpi, build_graph
from horizon_rfp_agents.knowledge.stores.sqlite import SQLiteStore

RUN = RUNS / "20261206-172114-base"


@pytest.fixture(scope="module")
def kg():
    assert (RUN / "slides.json").exists(), "submission run must stay committed"
    return build_graph(RUN)


def test_graph_has_every_layer_with_known_types(kg):
    st = kg.stats()
    for t in ("requirement", "kpi", "constraint", "evidence", "benchmark", "assumption", "bc_lever", "cost",
              "root_cause", "lever", "claim", "fact", "slide"):  # fmt: skip
        assert st["node_types"].get(t, 0) > 0, t
    assert set(st["node_types"]) <= set(NODE_TYPES)
    assert set(st["edge_types"]) <= set(EDGE_TYPES)
    assert kg.validate()["unknown_node_types"] == []


def test_every_kpi_requirement_is_linked_to_its_kpi(kg):
    kpi_reqs = [r for r in kg.nodes_of("requirement") if kg.g.nodes[r]["props"].get("category") == "kpi"]
    for r in kpi_reqs:
        assert any(d["type"] == "specifies" for _, _, d in kg.g.out_edges(r, data=True)), r


def test_match_kpi_is_unambiguous():
    kpis = [{"id": "K-OSA", "name": "On-shelf availability"}, {"id": "K-OTD", "name": "Supplier on-time delivery"}]
    assert _match_kpi("On-shelf availability 88% -> 97%", kpis) == "K-OSA"
    assert _match_kpi("Something unrelated", kpis) is None


def test_evidence_for_business_lever_follows_assumptions(kg):
    ids = {e["id"] for e in kg.evidence_for("L1")}
    assert {"ev:DB-45", "ev:DB-18", "ev:DB-14"} <= ids
    via = next(e["via"] for e in kg.evidence_for("L1") if e["id"] == "ev:DB-45")
    assert via == ["asm:A-WASTE"]


def test_evidence_for_research_lever_does_not_leak_kpi_benchmarks(kg):
    lever = kg.nodes_of("lever")[0]
    for e in kg.evidence_for(lever):
        assert not any(v.startswith(("kpi:", "bench:")) for v in e["via"])


def test_requirements_without_slide(kg):
    assert kg.requirements_without("slide") == []  # the submitted deck covers every requirement
    g = kg.g.copy()
    for s, t, k in list(g.edges(keys=True)):
        if t == "req:R-19" and s.startswith("slide:"):
            g.remove_edge(s, t, k)
    assert [n["id"] for n in KnowledgeGraph(g).requirements_without("slide")] == ["req:R-19"]


def test_impact_of_budget_cap_reaches_costs_facts_and_slides(kg):
    imp = kg.impact_of("C-01")
    assert imp["by_type"]["cost"] and imp["by_type"]["fact"]
    assert imp["slides_to_revise"], "a budget change must flag slides"
    assert "bc:model" in imp["by_type"]["business_case"]
    # every affected slide really has a dependency path to the constraint
    for s in imp["slides_to_revise"]:
        assert nx.has_path(kg.g, s, "con:C-01")


def test_impact_of_kpi_target_reaches_requirement_and_slides(kg):
    imp = kg.impact_of("K-OSA")
    assert "req:R-18" in imp["by_type"]["requirement"] and imp["slides_to_revise"]


def test_unknown_node_raises(kg):
    with pytest.raises(KeyError):
        kg.impact_of("NOPE-1")


def test_persist_round_trip_and_exports(kg, tmp_path):
    st = SQLiteStore(tmp_path / "kb.sqlite")
    st.save_graph("run", *kg.records())
    back = KnowledgeGraph.from_records(*st.load_graph("run"))
    assert back.stats() == kg.stats()
    assert back.impact_of("C-01")["affected_count"] == kg.impact_of("C-01")["affected_count"]

    js = kg.to_json()
    assert {"nodes", "edges", "node_types", "edge_types", "stats"} <= set(js)
    json.dumps(js, default=str)
    ids = {n["id"] for n in js["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in js["edges"])

    p = kg.write_graphml(tmp_path / "g.graphml")
    h = nx.read_graphml(p)
    assert h.number_of_nodes() == kg.g.number_of_nodes()


def test_data_only_graph_and_client_tables():
    kg = build_graph(None, tables={"waste": {"rows": 3, "columns": [{"name": "store", "type": "VARCHAR"}]}})
    assert kg.nodes_of("slide") == [] and kg.nodes_of("table") == ["table:waste"]
    assert kg.neighbours("column:waste.store")["out"][0]["id"] == "table:waste"
    # without slides, every requirement is reported as uncovered
    assert len(kg.requirements_without("slide")) == len(kg.nodes_of("requirement"))


def test_regional_benchmark_overlay(kg):
    assert "bench:K-REV@GCC" in kg.g
    assert any(e["id"].startswith("ev:GCC-") for e in kg.evidence_for("bench:K-REV@GCC"))
    assert "bench:K-REV@GCC" in kg.impact_of("GCC-01")["by_type"]["benchmark"]
