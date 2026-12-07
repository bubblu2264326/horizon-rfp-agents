"""The animated walkthrough (story.html): built from the run's facts, never inventing a number, gated with the deck."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from horizon_rfp_agents.render import load_run_spec
from horizon_rfp_agents.render.story import render_story, story_data

RUN = Path(__file__).resolve().parents[1] / "runs" / "20261207-134136-base"
pytestmark = pytest.mark.skipif(not (RUN / "facts.json").exists(), reason="submission run not present")


def _data_in(html: str) -> dict:
    m = re.search(r"window\.STORY=(\{.*?\});</script>", html, re.S)
    assert m, "walkthrough data block missing"
    return json.loads(m.group(1).replace("<\\/", "</"))


def test_story_renders_self_contained(tmp_path):
    out = render_story(load_run_spec(RUN), RUN, tmp_path / "story.html")
    html = out.read_text()
    assert html.startswith("<!doctype html>")
    assert "Illustrative animation" in html  # the disclaimer is always on screen
    assert 'href="deck.html"' in html  # hands over to the full proposal
    assert "@font-face{font-family:Geist" in html
    assert not re.search(r"""(src|href)=["']https?://""", html), "no CDN or network fetches"


def test_every_figure_is_a_fact_display(tmp_path):
    spec = load_run_spec(RUN)
    facts = json.loads((RUN / "facts.json").read_text())
    displays = {v["display"] for v in facts.values()}
    d = story_data(spec, RUN)
    assert d["f"] and set(d["f"].values()) <= displays
    for k in d["kpis"]:
        for field in ("today", "target", "range", "verdict"):
            assert not k[field] or k[field] in displays, (k["name"], field)
    for lv in d["levers"]:
        assert lv["v"] in displays
    html = render_story(spec, RUN, tmp_path / "story.html").read_text()
    assert _data_in(html)["f"] == d["f"]


def test_missing_facts_drop_scenes_not_invent_numbers(tmp_path):
    run = tmp_path / "run"
    shutil.copytree(RUN, run, ignore=shutil.ignore_patterns("deck_png", "*.pptx"))
    facts = json.loads((run / "facts.json").read_text())
    for k in [k for k in facts if k.startswith(("bc.", "lv."))]:
        del facts[k]
    (run / "facts.json").write_text(json.dumps(facts))
    d = story_data(load_run_spec(RUN), run)
    assert not d["levers"] and "bc.runrate_y3" not in d["f"] and "bc.g0_y1" not in d["f"]
    html = render_story(load_run_spec(RUN), run, tmp_path / "story.html").read_text()
    assert "has('bc.runrate_y3')" in html and "has('bc.g0_y1','bc.g1_total')" in html  # those scenes are guarded


def test_story_is_a_released_artefact():
    from horizon_rfp_agents.api import ARTEFACTS
    from horizon_rfp_agents.compliance.approval import GATED_ARTEFACTS

    assert ARTEFACTS["story.html"] == "text/html"
    assert "story.html" in GATED_ARTEFACTS  # withheld with the deck until a reviewer approves


def test_render_run_writes_story_beside_the_deck(tmp_path):
    from horizon_rfp_agents.render import render_run

    render_run(RUN, tmp_path)
    assert (tmp_path / "story.html").exists() and (tmp_path / "deck.html").exists()
    assert 'href="story.html"' in (tmp_path / "deck.html").read_text()


def test_scene_titles_name_the_runs_client(tmp_path):
    run = tmp_path / "run"
    shutil.copytree(RUN, run, ignore=shutil.ignore_patterns("deck_png", "*.pptx"))
    rfp = json.loads((run / "rfp.json").read_text())
    rfp["client"] = "Northwind Grocers"
    (run / "rfp.json").write_text(json.dumps(rfp))
    assert story_data(load_run_spec(run), run)["short"] == "Northwind"
    assert story_data(load_run_spec(RUN), RUN)["short"] == "Horizon"  # the shipped brief is unchanged
    html = render_story(load_run_spec(run), run, tmp_path / "story.html").read_text()
    assert "Where Horizon is today" not in html
