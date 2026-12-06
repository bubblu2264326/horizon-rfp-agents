"""Knowledge layer wired into the system: Research-agent retrieval flag, HTTP routes, CLI, retrieval eval."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from horizon_rfp_agents import knowledge
from horizon_rfp_agents.evidence import EvidencePack
from horizon_rfp_agents.knowledge.evaluation import load_eval, run_eval
from horizon_rfp_agents.knowledge.research_context import evidence_block
from kb_helpers import make_kb


@pytest.fixture(scope="module")
def kb(tmp_path_factory):
    kb = make_kb(tmp_path_factory.mktemp("kbi"))
    knowledge.set_knowledge(kb)
    yield kb
    knowledge.set_knowledge(None)


@pytest.fixture(scope="module")
def ev():
    return EvidencePack()


# ------------------------------------------------------------------------------------- research agent


def test_retrieval_off_keeps_prompts_byte_identical(ev, monkeypatch):
    """Guards the recorded LLM cache keys: with the flag off nothing about the prompt may change."""
    monkeypatch.delenv("HORIZON_RETRIEVAL", raising=False)
    items = ev.by_topics(["osa"])
    assert evidence_block(ev, "anything", items) == ev.catalogue(items)
    assert evidence_block(ev, "anything") == ev.catalogue()


def test_retrieval_on_gives_top_k_with_quotable_excerpts(ev, kb, monkeypatch):
    monkeypatch.setenv("HORIZON_RETRIEVAL", "on")
    block = evidence_block(ev, "why do stockouts happen: store ordering, forecasting, shelf replenishment", k=8)
    ids = {line.split("]")[0][1:] for line in block.splitlines() if line.startswith("[") and "QUOTE" not in line}
    assert 0 < len(ids) <= 8 and len(block) < len(ev.catalogue()) / 2
    assert "SOURCE EXCERPTS" in block
    # each excerpt is a verbatim slice of its item's cached source, so quoting from it passes gate G1
    prev = ""
    for line in block.split("SOURCE EXCERPTS")[1].splitlines():
        if line.startswith("    "):
            text = line.strip().strip(".").strip()
            eid = prev.split("]")[0][1:]
            ok, why = ev.verify_quote(eid, text[:200].rsplit(" ", 1)[0])
            assert ok, (eid, why)
        prev = line


def test_retrieval_on_respects_candidate_items_and_region(ev, kb, monkeypatch):
    monkeypatch.setenv("HORIZON_RETRIEVAL", "on")
    items = ev.by_topics(["supplier"])
    block = evidence_block(ev, "supplier on-time in-full", items, region="GCC")
    listed = [ln.split("]")[0][1:] for ln in block.splitlines() if ln.startswith("[") and "source excerpt" not in ln]
    assert listed and set(listed) <= {e.id for e in items}


def test_retrieval_failure_falls_back_to_full_catalogue(ev, monkeypatch):
    monkeypatch.setenv("HORIZON_RETRIEVAL", "on")

    class Broken:
        def evidence_for(self, *a, **k):
            raise RuntimeError("index unavailable")

    assert evidence_block(ev, "q", knowledge=Broken()) == ev.catalogue()


# ------------------------------------------------------------------------------------- HTTP API


@pytest.fixture(scope="module")
def client(kb):
    from horizon_rfp_agents import api as api_module

    return TestClient(api_module.app)


def test_api_search(client):
    r = client.get("/api/kb/search", params={"q": "food waste Tesco", "k": 3, "min_reliability": "A"})
    assert r.status_code == 200
    hits = r.json()["hits"]
    assert len(hits) == 3 and all(h["meta"]["reliability"] == "A" and h["citation"] for h in hits)
    assert client.get("/api/kb/search", params={"q": "x"}).status_code == 422


def test_api_evidence_and_methods_and_stats(client):
    assert client.get("/api/kb/evidence", params={"q": "supplier OTIF definition"}).json()["items"]
    m = client.get("/api/kb/methods", params={"applies_to": "kpi", "check": "code"}).json()
    assert m["methods"] and m["rules"] and m["cases"]
    assert client.get("/api/kb/stats").json()["chunks"] > 0


def test_api_graph(client):
    g = client.get("/api/kb/graph", params={"run": "20261206-172114-base"}).json()
    assert g["stats"]["node_types"]["slide"] > 0
    imp = client.get("/api/kb/graph/impact", params={"node": "C-01", "run": "20261206-172114-base"}).json()
    assert imp["slides_to_revise"]
    assert client.get("/api/kb/graph/impact", params={"node": "ZZZ"}).status_code == 404


# ------------------------------------------------------------------------------------- CLI


def test_cli_search_methods_graph(kb, capsys, tmp_path):
    from horizon_rfp_agents.cli import main

    main(["kb", "search", "Walmart lowered its OTIF thresholds for suppliers", "-k", "8", "--json"])
    hits = json.loads(capsys.readouterr().out)
    assert any("DB-61" in h["meta"]["evidence_ids"] for h in hits)
    main(["kb", "methods", "--applies-to", "kpi", "--check", "code"])
    assert "[FC-01]" in capsys.readouterr().out
    main(["kb", "graph", "--run", "20261206-172114-base", "--export", str(tmp_path), "--gaps"])
    out = capsys.readouterr().out
    assert (tmp_path / "knowledge_graph.json").exists() and (tmp_path / "knowledge_graph.graphml").exists()
    assert '"requirements_without_slide": []' in out


# ------------------------------------------------------------------------------------- retrieval eval


def test_eval_set_is_valid(ev):
    cases = load_eval()
    assert len(cases) >= 20 and len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        assert set(c["expected"]) <= set(ev.items), c["id"]


def test_offline_retrieval_quality_floor(kb):
    """Offline guard (hash embedder, so mostly the BM25 + contextual-header leg). Real-model numbers are
    in docs/knowledge.md and guarded by test_model_retrieval_quality when the model index exists."""
    res = run_eval(kb.retriever, [c for c in load_eval() if c.get("lang", "en") == "en"])
    assert res["all"]["recall@5"] >= 0.85, res["all"]
    assert res["all"]["mrr"] >= 0.7, res["all"]


def test_model_retrieval_quality():
    """Real-model guard: runs only when `horizon kb ingest` has built the default e5 index locally."""
    from horizon_rfp_agents.knowledge import KBSettings, Knowledge

    s = KBSettings()
    if s.backend != "sqlite" or not s.sqlite_path.exists() or not s.model_cache.exists():
        pytest.skip("no local model index (run `uv run horizon kb ingest`)")
    kb = Knowledge(settings=s)
    if kb.store.stats().get("embed_model") != s.embed_model or kb.store.stats()["chunks"] < 1000:
        pytest.skip("local index was built with another model or is incomplete")
    kb._checked = True  # evaluate the index as built; do not re-ingest inside a test
    res = run_eval(kb.retriever, load_eval())
    assert res["en"]["recall@5"] >= 0.9, res["en"]
    assert res["en"]["mrr"] >= 0.75, res["en"]
    assert res["ar"]["recall@10"] >= 0.5, res["ar"]
