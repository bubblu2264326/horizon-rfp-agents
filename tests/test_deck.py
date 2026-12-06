"""Deck renderers: shared spec, native PPTX charts + builds, animated HTML deck, extras and visual QA (offline)."""

import html
import json
import re
import shutil
import zipfile
from pathlib import Path

import pytest
from lxml import etree
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE

from horizon_rfp_agents.render import load_run_spec, render_outputs
from horizon_rfp_agents.render import theme as T
from horizon_rfp_agents.render.extras import (
    Compliance,
    ComplianceSlide,
    DeckExtras,
    load_extras,
    parse_compliance,
    seasonality_from_facts,
)
from horizon_rfp_agents.render.html_renderer import render_html
from horizon_rfp_agents.render.pptx_anim import build_timing, validate_timing
from horizon_rfp_agents.render.pptx_renderer import PptxRenderer
from horizon_rfp_agents.render.qa import FakeVisionReviewer, check_pptx, run_qa, vision_review
from horizon_rfp_agents.render.spec import Box, DeckSpec, Element, SlideSpec, build_spec

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs" / "20261206-172114-base"
FIX = ROOT / "tests" / "fixtures" / "deck"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


@pytest.fixture(scope="module")
def spec() -> DeckSpec:
    return load_run_spec(RUN)


@pytest.fixture(scope="module")
def out(spec, tmp_path_factory) -> dict:
    d = tmp_path_factory.mktemp("deck")
    rep = render_outputs(spec, d, builds=True)
    return {"dir": d, "pptx": d / "deck.pptx", "html": d / "deck.html", "qa": rep}


def _slides_json() -> list[dict]:
    return json.loads((RUN / "slides.json").read_text())


# ----------------------------------------------------------------------------- spec
def test_spec_maps_layout_hints_to_visuals(spec):
    by_id = {s.id: s for s in spec.slides}
    assert [s.id for s in spec.slides] == [s["id"] for s in _slides_json()]
    assert by_id["S04"].visual == "process_flow"  # root-cause slide gets the supply-chain flow
    assert by_id["S05"].visual == "kpi_realism_table"  # rendered as a range/bullet chart
    assert by_id["S09"].visual == "benefit_waterfall"
    assert by_id["S10"].visual == "investment_profile"
    assert by_id["S11"].visual == "roadmap_table"  # rendered as a Gantt
    assert by_id["S01"].kind == "title"
    assert by_id["S14"].section == "Appendix"
    kinds = {e.kind for s in spec.slides for e in s.elements}
    assert {"chart", "flow", "gantt", "tiles", "capbar", "table", "bullets"} <= kinds


def test_spec_keeps_every_word_of_the_reviewed_slide_text(spec):
    """The renderer lays text out; it never rewrites what QA reviewed."""
    for sd, s in zip(_slides_json(), spec.slides, strict=True):
        blob = json.dumps([e.data for e in s.elements], ensure_ascii=False)
        assert sd["title"] == s.title
        for side in ("left", "right"):
            for b in (sd.get(side) or {}).get("bullets", []):
                assert json.dumps(b, ensure_ascii=False)[1:-1] in blob, (s.id, b)


def test_every_slide_has_action_title_takeaway_sources_and_bounded_builds(spec):
    for s in spec.slides:
        roles = {e.role for e in s.elements}
        assert "title" in roles and "takeaway" in roles and "footer" in roles
        assert 1 <= s.steps <= T.MAX_BUILD_STEPS
        if s.kind != "title":
            assert "tracker" in roles
            foot = next(e for e in s.elements if e.role == "footer").data["text"]
            assert foot.startswith("Sources:")
        for e in s.elements:
            assert e.box.x >= -0.01 and e.box.y >= -0.01
            assert e.box.right <= T.SLIDE_W + 0.01 and e.box.bottom <= T.SLIDE_H + 0.01, (s.id, e.id)


def test_chart_numbers_come_from_the_business_case(spec):
    bc = json.loads((RUN / "business_case.json").read_text())
    s09 = next(s for s in spec.slides if s.id == "S09")
    wf = next(e for e in s09.elements if e.kind == "chart")
    assert wf.data["type"] == "waterfall"
    lf = bc["scenarios"]["base"]["lever_flows"]
    assert wf.data["steps"][0] == round(lf["L1"][-1], 2)
    assert wf.data["total"] == pytest.approx(bc["scenarios"]["base"]["runrate_y3"], abs=0.02)
    s10 = next(s for s in spec.slides if s.id == "S10")
    cap = next(e for e in s10.elements if e.kind == "capbar")
    facts = json.loads((RUN / "facts.json").read_text())
    assert cap.data["segments"][0]["value"] == pytest.approx(facts["bc.g0_y1"]["value"], abs=0.005)
    assert sum(sg["value"] for sg in cap.data["segments"]) == pytest.approx(facts["bc.cost_total"]["value"], abs=0.01)


def test_single_highlight_colour(spec):
    """Grey-first: the only saturated colour used for data is the accent."""
    allowed = {T.ACCENT, T.GREY_900, T.GREY_700, T.GREY_500, T.GREY_300, T.GREY_200, T.GREY_100}
    for s in spec.slides:
        for e in s.elements:
            if e.kind != "chart":
                continue
            for ser in e.data.get("series", []):
                for c in [*(ser.get("colors") or []), ser.get("color")]:
                    assert c is None or c in allowed, (s.id, c)
            for c in e.data.get("colors", []):
                assert c in allowed


# ----------------------------------------------------------------------------- PPTX
def test_pptx_charts_are_native_and_editable(out):
    prs = Presentation(str(out["pptx"]))
    assert len(prs.slides) == 14
    assert prs.slide_width == int(T.SLIDE_W * 914400) and prs.slide_height == int(T.SLIDE_H * 914400)
    types = {}
    for i, sl in enumerate(prs.slides, 1):
        for sh in sl.shapes:
            assert sh.shape_type != 13, "no pictures: charts must be native"
            if getattr(sh, "has_chart", False) and sh.has_chart:
                types[i] = sh.chart.chart_type
                assert sh.chart.plots[0].categories, "chart has its own editable data"
    assert types[5] == XL_CHART_TYPE.BAR_STACKED  # KPI range / bullet chart
    assert types[9] == XL_CHART_TYPE.COLUMN_STACKED  # waterfall
    assert types[10] == XL_CHART_TYPE.COLUMN_STACKED  # investment by gate
    with zipfile.ZipFile(out["pptx"]) as z:
        charts = [n for n in z.namelist() if re.match(r"ppt/charts/chart\d+\.xml", n)]
        embedded = [n for n in z.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx")]
    assert len(charts) == 3 and len(embedded) == 3  # each chart carries its workbook (Edit Data works)


def test_pptx_has_speaker_notes_and_diagrams_as_shapes(out):
    prs = Presentation(str(out["pptx"]))
    s04 = prs.slides[3]
    texts = " ".join(sh.text_frame.text for sh in _walk(s04.shapes) if sh.has_text_frame)
    for label in ("Suppliers", "Distribution centres", "Store ordering", "Shelf", "65%", "$15M"):
        assert label in texts
    for sl in prs.slides:
        assert sl.has_notes_slide and sl.notes_slide.notes_text_frame.text.strip()


def _walk(shapes):
    for sh in shapes:
        if sh.shape_type == 6:
            yield from _walk(sh.shapes)
        else:
            yield sh


def test_pptx_build_xml_is_valid(out):
    """Parse the saved slide XML straight from the package and check the p:timing structure."""
    with zipfile.ZipFile(out["pptx"]) as z:
        names = sorted(
            (n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
            key=lambda n: int(re.findall(r"\d+", n)[0]),
        )
        assert len(names) == 14
        for n in names:
            root = etree.fromstring(z.read(n))
            timing = root.find(f"{P}timing")
            assert timing is not None, n
            assert validate_timing(root) == [], n
            kids = [etree.QName(c).localname for c in root]
            assert kids.index("timing") > kids.index("cSld")
            clicks = [c for c in timing.iter(f"{P}cTn") if c.get("nodeType") == "clickEffect"]
            assert 1 <= len(clicks) <= T.MAX_BUILD_STEPS
            for c in timing.iter(f"{P}cTn"):
                if c.get("presetClass"):
                    assert c.get("presetClass") == "entr" and c.get("presetID") in ("1", "10")
            assert all(s.get("val") == "visible" for s in timing.iter(f"{P}strVal"))


def test_builds_follow_reading_order(spec, out):
    r = PptxRenderer(spec, builds=True)
    r.render(out["dir"] / "order.pptx")
    for s in spec.slides:
        steps = sorted({e.step for e in s.elements if e.step})
        assert len(r.build_map[s.id]) == len(steps)
    s05 = next(s for s in spec.slides if s.id == "S05")
    order = [e.role for e in sorted((e for e in s05.elements if e.step), key=lambda e: e.step)]
    assert order.index("visual") < order.index("column") < order.index("takeaway")


def test_builds_can_be_switched_off(spec, tmp_path, monkeypatch):
    monkeypatch.setenv("HORIZON_DECK_BUILDS", "0")
    p = PptxRenderer(spec).render(tmp_path / "static.pptx")
    with zipfile.ZipFile(p) as z:
        assert not any(b"<p:timing" in z.read(n) for n in z.namelist() if n.startswith("ppt/slides/slide"))


def test_build_timing_unit():
    t = build_timing([[2, 3], [4]], text_spids={2, 4})
    types = [c.get("nodeType") for c in t.iter(f"{P}cTn")]
    assert types.count("tmRoot") == 1 and types.count("mainSeq") == 1
    assert types.count("clickEffect") == 2 and types.count("withEffect") == 1
    ids = [c.get("id") for c in t.iter(f"{P}cTn")]
    assert len(ids) == len(set(ids))
    assert [b.get("spid") for b in t.iter(f"{P}bldP")] == ["2", "4"]  # text shapes only, never the group 3
    kids = [etree.QName(c).localname for c in t]
    assert kids == ["tnLst", "bldLst"]


# ----------------------------------------------------------------------------- HTML
def test_html_contains_every_slide_and_no_external_urls(out):
    doc = out["html"].read_text(encoding="utf-8")
    for sd in _slides_json():
        assert f'id="{sd["id"]}"' in doc
        assert html.escape(sd["title"], quote=True) in doc
        for b in (sd.get("right") or {}).get("bullets", []):
            assert html.escape(b, quote=True) in doc
    assert not re.search(r"https?://", doc), "deck.html must be self-contained"
    assert "<link" not in doc and "@import" not in doc and "src=" not in doc
    assert doc.count('class="slide') == 14


def test_html_presentation_features(out):
    doc = out["html"].read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in doc  # accessibility
    assert "@media print" in doc and "@page" in doc  # print to PDF, one slide per page
    assert 'aria-live="polite"' in doc and 'aria-roledescription="slide"' in doc
    assert "ArrowRight" in doc and "notes" in doc  # keyboard navigation + speaker notes view
    assert re.search(r'data-step="[1-9]"', doc)  # progressive reveal
    assert 'class="stock"' in doc and "pulse" in doc  # animated flow + pulsing hotspots
    assert 'class="grow-y' in doc and 'class="grow-x' in doc  # animated SVG charts


def test_html_and_pptx_show_the_same_chart_numbers(spec, out):
    doc = out["html"].read_text(encoding="utf-8")
    prs = Presentation(str(out["pptx"]))
    chart = next(sh.chart for sh in prs.slides[8].shapes if getattr(sh, "has_chart", False) and sh.has_chart)
    vis = list(chart.plots[0].series[1].values)
    s09 = next(s for s in spec.slides if s.id == "S09")
    wf = next(e for e in s09.elements if e.kind == "chart").data
    assert vis[:-1] == pytest.approx(wf["steps"]) and vis[-1] == pytest.approx(wf["total"])
    for v in [*wf["steps"], wf["total"]]:
        assert T.fmt_val(v, wf) in doc


# ----------------------------------------------------------------------------- extras
def test_compliance_v1_slide_block_renders_as_appendix(tmp_path):
    raw = json.loads((FIX / "compliance_v1.json").read_text())
    c = parse_compliance(raw)
    assert isinstance(c, ComplianceSlide)
    assert c.title() == "How AI was used to prepare this proposal"
    assert c.summary_bullets() == raw["slide"]["bullets"]
    tiles = {t["label"]: t for t in c.tiles()}
    assert tiles["All processing in GCC"]["value"] == "No" and tiles["All processing in GCC"]["hot"]
    assert tiles["Human review"]["hot"]  # awaiting approval is highlighted, never hidden
    assert "awaiting approval" in c.takeaway()
    rows = c.table_rows()
    assert any(r[0] == "Human review" for r in rows) and c.hot_rows(rows)


def test_generic_compliance_and_absent_inputs():
    c = parse_compliance(json.loads((FIX / "compliance_generic.json").read_text()))
    assert isinstance(c, Compliance) and c.redactions.count == 6 and c.approved_reviews() == 1
    assert "1 of 2" in c.takeaway()
    assert parse_compliance(None) is None
    ex = load_extras(None, {}, {})
    assert ex.compliance is None and ex.seasonality is None


def test_seasonality_from_facts_registry():
    facts = json.loads((FIX / "seasonality_facts.json").read_text())
    s = seasonality_from_facts(facts)
    names = [w.name for w in s.windows]
    assert "Ramadan 2027" in names and "Eid al-Fitr" in names and "Eid al-Adha" in names
    r27 = next(w for w in s.windows if w.name == "Ramadan 2027")
    eid = next(w for w in s.windows if w.name == "Eid al-Fitr" and w.start.year == 2027)
    assert r27.start.isoformat() == facts["season.ramadan_2027.start"]["value"]
    assert (eid.start - r27.end).days == 1  # Ramadan ends the day before Eid al-Fitr
    assert any(w.kind == "prep" for w in s.windows)
    assert "Umm al-Qura" in s.caveat
    assert len(s.summary_bullets()) <= 5


def _small_run(tmp_path, drop=("S07", "S12")) -> Path:
    d = tmp_path / "run"
    d.mkdir()
    for n in ("rfp", "facts", "business_case", "manifest"):
        shutil.copy(RUN / f"{n}.json", d / f"{n}.json")
    slides = [s for s in _slides_json() if s["id"] not in drop]
    (d / "slides.json").write_text(json.dumps(slides))
    return d


def test_appendices_are_added_within_the_slide_cap(tmp_path):
    d = _small_run(tmp_path)
    shutil.copy(FIX / "compliance_v1.json", d / "compliance.json")
    facts = json.loads((d / "facts.json").read_text())
    facts.update(json.loads((FIX / "seasonality_facts.json").read_text()))
    (d / "facts.json").write_text(json.dumps(facts))
    spec = load_run_spec(d)
    assert [s.visual for s in spec.slides[-2:]] == ["compliance_summary", "seasonality_timeline"]
    assert len(spec.slides) == 14
    gantt = next(e for s in spec.slides if s.visual == "roadmap_table" for e in s.elements if e.kind == "gantt")
    assert gantt.data["windows"], "peak windows are overlaid on the roadmap"
    labels = [w["text"] for w in gantt.data["windows"] if w["text"]]
    assert labels and all("prep" not in t for t in labels)
    rep = render_outputs(spec, d)
    assert rep["passed"], rep["issues"]
    # the full 14-slide deck + compliance hits the 15 cap: seasonality is skipped with a warning, not forced in
    full = build_spec(
        _slides_json(),
        spec_rfp(d),
        spec_facts(d),
        json.loads((d / "business_case.json").read_text()),
        [],
        None,
        DeckExtras(
            compliance=parse_compliance(json.loads((FIX / "compliance_v1.json").read_text())),
            seasonality=seasonality_from_facts(facts),
        ),
    )
    assert len(full.slides) == 15 and any("seasonality_timeline" in w for w in full.warnings)


def spec_rfp(d):
    from horizon_rfp_agents.state import RFP

    return RFP.model_validate(json.loads((d / "rfp.json").read_text()))


def spec_facts(d):
    from horizon_rfp_agents.state import Fact

    return {k: Fact.model_validate(v) for k, v in json.loads((d / "facts.json").read_text()).items()}


# ----------------------------------------------------------------------------- QA
def test_qa_passes_on_the_sample_run(out):
    rep = out["qa"]
    assert rep["passed"], [i for i in rep["issues"] if i["severity"] == "error"]
    assert all(s["min_font_pt"] is None or s["min_font_pt"] >= T.MIN_FONT_PT for s in rep["slides"])
    assert (out["dir"] / "deck_qa.json").exists()


def _one_slide(*elements) -> DeckSpec:
    s = SlideSpec(id="S01", index=1, title="t", elements=list(elements))
    return DeckSpec(client="c", title="t", sections=[], slides=[s])


def test_qa_catches_overflow_overlap_small_font_bounds_and_contrast(tmp_path):
    long = " ".join(["overflowing"] * 120)
    spec = _one_slide(
        Element(id="a", kind="text", box=Box(x=1, y=1, w=2, h=0.4), data={"text": long, "size": 12}),
        Element(id="b", kind="text", box=Box(x=1.5, y=1.1, w=2, h=0.4), data={"text": "overlap", "size": 12}),
        Element(id="c", kind="text", box=Box(x=5, y=5, w=2, h=0.4), data={"text": "tiny", "size": 6}),
        Element(id="d", kind="text", box=Box(x=12.5, y=7, w=2, h=0.4), data={"text": "off", "size": 10}),
        Element(
            id="e", kind="text", box=Box(x=5, y=3, w=3, h=0.4), data={"text": "faint", "size": 10, "color": "DDDDDD"}
        ),
    )
    p = PptxRenderer(spec, builds=False).render(tmp_path / "bad.pptx")
    checks = {i["check"] for i in check_pptx(p, spec)["issues"]}
    assert {"overflow", "overlap", "font", "bounds", "contrast"} <= checks


def test_contrast_and_metrics_helpers():
    assert T.contrast_ratio("000000", "FFFFFF") == pytest.approx(21.0)
    assert T.contrast_ratio(T.WHITE, T.NAVY) > 7
    assert T.contrast_ratio(T.ACCENT, T.WHITE) >= 4.5 and T.contrast_ratio(T.ACCENT, T.ACCENT_SOFT) >= 4.5
    assert T.wrap_lines("word " * 40, 12, 2.0) > T.wrap_lines("word " * 40, 12, 6.0)


def test_vision_review_hook_with_offline_fake(spec, tmp_path):
    pngs = []
    for s in spec.slides[:3]:
        p = tmp_path / f"{s.id}.png"
        p.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        pngs.append(p)
    fake = FakeVisionReviewer(flag_slides={"S02"})
    found = vision_review(spec, pngs, fake)
    assert fake.calls == ["S01", "S02", "S03"]
    assert [f.slide_id for f in found] == ["S02"]


def test_html_check_flags_external_urls(spec, tmp_path):
    from horizon_rfp_agents.render.qa import check_html

    p = render_html(spec, tmp_path / "deck.html")
    assert check_html(spec, p) == []
    p.write_text(p.read_text() + '<img src="https://example.com/x.png">')
    assert any(i.check == "offline" for i in check_html(spec, p))


def test_api_serves_the_html_deck():
    from horizon_rfp_agents.api import ARTEFACTS
    from horizon_rfp_agents.compliance.approval import GATED_ARTEFACTS

    assert ARTEFACTS["deck.html"] == "text/html" and "deck_qa.json" in ARTEFACTS
    assert "deck.html" in GATED_ARTEFACTS  # a client deliverable, released with the PPTX


# ----------------------------------------------------------------------------- browser (optional)
def _browser_ok() -> bool:
    from horizon_rfp_agents.render import browser

    return browser.available() and browser.find_chrome() is not None


@pytest.mark.skipif(not _browser_ok(), reason="needs playwright + a Chromium/Chrome binary")
def test_browser_screenshots_and_layout(out, tmp_path):
    from horizon_rfp_agents.render.browser import layout_issues, screenshot_slides

    shots = screenshot_slides(out["html"], tmp_path, scale=0.3, slides=[1, 4])
    assert shots and all(p.read_bytes().startswith(b"\x89PNG") for p in shots)
    assert layout_issues(out["html"]) == []
    rep = run_qa(load_run_spec(RUN), out["pptx"], out["html"], browser=True)
    assert rep["browser_checks"] and rep["passed"]
