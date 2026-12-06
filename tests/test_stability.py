"""Run-to-run stability score: components, majority vote, and `horizon stability` end to end (offline)."""

import json

from fake_llm import FakeLLM
from horizon_rfp_agents.quality.stability import (
    headline_similarity,
    lever_agreement,
    snapshot_from_run,
    stability_score,
)

LEV = [
    {"id": "LV-1", "name": "Fresh ordering", "category": "waste"},
    {"id": "LV-2", "name": "Shelf replenishment", "category": "lost_sales"},
]


def snap(levers=LEV, verdicts=None, numbers=None, headline="Fund a pilot now: three of eight targets fail."):
    return {
        "levers": levers,
        "verdicts": verdicts or {"K-OSA": "Unrealistic", "K-WASTE": "Stretch"},
        "numbers": numbers or {"bc.g0_y1": "$2.1M", "c.budget_cap": "$8M"},
        "headline": headline,
        "titles": ["A title", "B title"],
        "gates": {"G6": True, "G13": True},
    }


def test_identical_runs_score_one():
    r = stability_score([snap(), snap(), snap()])
    assert r["score"] == 1.0 and r["runs"] == 3
    assert r["majority"]["lever_categories"] == ["waste", "lost_sales"] and r["majority"]["lever_agreement"] == 1.0


def test_each_component_detects_drift():
    base = stability_score([snap(), snap()])["score"]
    for other in (
        snap(levers=list(reversed(LEV))),
        snap(verdicts={"K-OSA": "Stretch", "K-WASTE": "Stretch"}),
        snap(numbers={"bc.g0_y1": "$2.4M", "c.budget_cap": "$8M"}),
        snap(headline="Invest boldly across every store this year to transform the business."),
    ):
        r = stability_score([snap(), other])
        assert r["score"] < base


def test_majority_vote_across_runs():
    r = stability_score([snap(), snap(), snap(verdicts={"K-OSA": "Stretch", "K-WASTE": "Stretch"})])
    assert r["majority"]["verdicts"] == {"K-OSA": "Unrealistic", "K-WASTE": "Stretch"}
    assert 0 < r["components"]["verdicts"] < 1


def test_similarity_helpers():
    assert headline_similarity("a b c", "a b c") == 1.0
    assert headline_similarity("a b c", "x y z") == 0.0
    assert lever_agreement(LEV, LEV) == 1.0
    assert lever_agreement(LEV, list(reversed(LEV))) < 1.0


def test_horizon_stability_end_to_end(world, tmp_path, monkeypatch):
    """`horizon stability --runs 2` on the fake LLM: two runs, a score, written into both manifests."""
    from horizon_rfp_agents import cli, config, llm, report, service

    monkeypatch.setattr(config, "RUNS", tmp_path)
    monkeypatch.setattr(service, "RUNS", tmp_path)
    monkeypatch.setattr(report.shutil, "which", lambda name: None)
    monkeypatch.setattr(llm, "LLM", lambda mode=None, compliance=None, **_: FakeLLM(world.ev, compliance=compliance))
    result, dirs = cli.run_stability(world.rfp, 2, "replay")
    assert len(dirs) == 2 and result["score"] == 1.0
    for d in dirs:
        man = json.loads((d / "manifest.json").read_text())
        assert man["stability"]["score"] == 1.0 and len(man["stability"]["compared_runs"]) == 2
        s = snapshot_from_run(d)
        assert s["levers"] and s["verdicts"]["K-OSA"] == "Unrealistic" and s["headline"]
    assert list(tmp_path.glob("*-stability.json"))
