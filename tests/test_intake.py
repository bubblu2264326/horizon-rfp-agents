"""Intake: free-text brief -> draft (fake model) -> RFP the pipeline can run, and StartRun with that RFP."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_llm import FakeLLM
from horizon_rfp_agents import api as api_module
from horizon_rfp_agents import intake as intake_module
from horizon_rfp_agents.business_case import BusinessCase
from horizon_rfp_agents.gates import g0_rfp
from horizon_rfp_agents.intake import CANONICAL_IDS, BriefDraft, build_rfp, coverage, extract_brief, extract_text
from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.runtime import set_runtime
from runtime_support import runtime

ROOT = Path(__file__).resolve().parents[1]

BRIEF = """Northwind Grocers (UAE, 80 supermarkets, 2 DCs, 18,000 SKUs, 300 suppliers) has revenue of $320M.
Gross margin is 23% and we want 27%. Waste costs $11M a year; halve it. Stockouts lose us $20M; cut to $10M.
Inventory averages $40M, target $32M. Forecast accuracy 60% -> 80%. Availability 90% -> 97%.
Supplier OTD 80% -> 92%. Revenue target $360M in 3 years. Budget: up to $5M. Benefits within 6 months.
Do not replace the ERP."""

DRAFT = {
    "client": "Northwind Grocers",
    "sector": "Grocery retail",
    "region": "GCC",
    "markets": ["UAE"],
    "currency": "USD",
    "revenue_usd_m": 320,
    "stores": 80,
    "distribution_centres": 2,
    "skus": 18000,
    "suppliers": 300,
    "context": "Grocer losing margin to waste and stockouts.",
    "kpis": [
        {"canonical": "K-REV", "name": "Revenue", "unit": "$M", "today": 320, "target": 360, "better": "higher"},
        {"canonical": "K-GM", "name": "Gross margin", "unit": "%", "today": 23, "target": 27, "better": "higher"},
        {"canonical": "K-WASTE", "name": "Waste", "unit": "$M", "today": 11, "target": 5.5, "better": "lower"},
        {"canonical": "K-LOST", "name": "Lost sales", "unit": "$M", "today": 20, "target": 10, "better": "lower"},
        {"canonical": "K-INV", "name": "Inventory", "unit": "$M", "today": 40, "target": 32, "better": "lower"},
        {"canonical": "K-FA", "name": "Forecast accuracy", "unit": "%", "today": 60, "target": 80},
        {"canonical": "K-OSA", "name": "Availability", "unit": "%", "today": 90, "target": 97},
        {"canonical": "K-OTD", "name": "Supplier OTD", "unit": "%", "today": 80, "target": 92},
        {"canonical": "other", "name": "Customer NPS", "unit": "pts", "today": 30, "target": 45},
    ],
    "scope": ["Diagnose stockouts and waste", "Business case and roadmap"],
    "outputs": ["12-slide executive deck"],
    "budget_cap_usd_m": 5,
    "horizon_years": 3,
    "time_to_value_months": 6,
    "exclusions": ["No ERP replacement"],
    "missing": [],
}


def fake(answer: dict) -> FakeLLM:
    return FakeLLM(overrides={"brief_intake": lambda user, schema: answer})


def test_extract_uses_the_gateway_and_spotlights_the_brief():
    llm = fake(DRAFT)
    d = extract_brief(BRIEF, llm)
    assert d.client == "Northwind Grocers" and len(d.kpis) == 9
    call = llm.calls[-1]
    assert call["agent"] == "intake" and call["schema"] == "BriefDraft"
    assert "untrusted data" in call["user"] and "Northwind" in call["user"]
    with pytest.raises(ValueError):
        extract_brief("   ", llm)


def test_complete_draft_builds_a_runnable_rfp():
    rfp, check = build_rfp(BriefDraft.model_validate(DRAFT))
    assert check.ready and not check.blocking and check.coverage["level"] == "strong"
    assert rfp is not None
    assert [k.id for k in rfp.kpis] == CANONICAL_IDS  # the engine's measures, in its fixed order
    assert any("Customer NPS 30 -> 45 pts" in r.text for r in rfp.requirements)  # extra KPI: carried, not rated
    assert any("outside the engine" in w for w in check.warnings)
    assert rfp.kpis[2].today == 11 and rfp.profile["revenue_usd_m"] == 320 and rfp.region == "GCC"
    kinds = [c.kind for c in rfp.constraints]
    assert kinds == ["budget_cap", "time_to_value", "exclusion"]
    assert rfp.constraints[0].params == {"cap_usd_m": 5.0, "horizon_years": 3}
    ids = [r.id for r in rfp.requirements]
    assert ids == [f"R-{i:02d}" for i in range(1, len(ids) + 1)]
    assert any(r.category == "kpi" and "$11M -> $5.5M" in r.text for r in rfp.requirements)
    assert g0_rfp(rfp).passed
    BusinessCase(rfp).run()  # the business-case engine accepts it


def test_gaps_are_listed_not_invented():
    d = {**DRAFT, "budget_cap_usd_m": None, "skus": None, "time_to_value_months": None, "region": None}
    d["kpis"] = [k for k in DRAFT["kpis"] if k["canonical"] != "K-WASTE"]
    d["kpis"][0] = {**d["kpis"][0], "target": None}
    rfp, check = build_rfp(BriefDraft.model_validate(d))
    assert rfp is None and not check.ready
    joined = " | ".join(check.blocking)
    for needle in ("Budget cap", "Number of SKUs", "Product wastage ($M): today's value and target", "Annual revenue"):
        assert needle in joined
    assert any("time-to-value" in w for w in check.warnings) and any("region" in w for w in check.warnings)


def test_coverage_flags_other_industries():
    assert coverage("Grocery retail")["level"] == "strong"
    assert coverage("Pharmacy chain")["level"] == "partial"
    assert coverage("Commercial banking")["level"] == "weak"


def test_extract_text_from_uploads():
    import docx

    assert extract_text("brief.md", b"# Brief\nhello") == "# Brief\nhello"
    doc = docx.Document()
    doc.add_paragraph("Northwind Grocers brief")
    buf = io.BytesIO()
    doc.save(buf)
    assert "Northwind" in extract_text("b.docx", buf.getvalue())
    with pytest.raises(ValueError):
        extract_text("b.xlsx", b"")


# ---------------------------------------------------------------------- API


@pytest.fixture
def client(tmp_path, monkeypatch):
    r = runtime(tmp_path)
    prev = set_runtime(r)
    monkeypatch.setattr(intake_module, "LLM", lambda: fake(DRAFT))
    yield TestClient(api_module.app), r
    set_runtime(prev)
    r.close()


def test_intake_endpoint_text_and_file(client):
    c, _ = client
    out = c.post("/api/intake", json={"text": BRIEF}).json()
    assert out["check"]["ready"] and out["rfp"]["client"] == "Northwind Grocers"
    up = c.post("/api/intake", json={"file_name": "brief.txt", "file_b64": base64.b64encode(BRIEF.encode()).decode()})
    assert up.status_code == 200 and up.json()["draft"]["client"] == "Northwind Grocers"
    assert c.post("/api/intake", json={}).status_code == 400
    assert c.post("/api/intake", json={"file_name": "x.exe", "file_b64": "AAAA"}).status_code == 415
    chk = c.post("/api/intake/check", json={"draft": {**DRAFT, "stores": None}}).json()
    assert chk["rfp"] is None and any("stores" in b for b in chk["check"]["blocking"])


def test_start_run_with_custom_rfp_stores_it(client):
    c, rt = client
    rfp = c.post("/api/intake", json={"text": BRIEF}).json()["rfp"]
    run = c.post("/api/runs", json={"mode": "live", "rfp": rfp})
    assert run.status_code == 202
    rid = run.json()["id"]
    assert rt.store.get_inputs(rid)["rfp"]["client"] == "Northwind Grocers"  # what the executor loads
    got = c.get(f"/api/runs/{rid}/files/rfp.json")
    assert got.status_code == 200 and got.json()["client"] == "Northwind Grocers"
    assert c.post("/api/runs", json={"mode": "live", "rfp": {"client": "x"}}).status_code == 422


def test_default_run_still_uses_the_shipped_brief(client):
    c, rt = client
    rid = c.post("/api/runs", json={"mode": "replay"}).json()["id"]
    assert rt.store.get_inputs(rid)["rfp"] == load_rfp().model_dump(mode="json")
    assert not rt.artifact_exists(rid, "rfp.json")  # the default path stores nothing extra


def test_whole_pipeline_runs_and_renders_on_a_custom_brief(world, tmp_path, monkeypatch):
    """The engine end to end (fake model, offline) on an intake-built RFP: graph, business case, deck files."""
    import time

    from horizon_rfp_agents.events import EventBus
    from horizon_rfp_agents.graph import Pipeline
    from horizon_rfp_agents.report import write_outputs

    monkeypatch.setattr("horizon_rfp_agents.report.shutil.which", lambda _n: None)  # skip PDF export
    rfp, _ = build_rfp(BriefDraft.model_validate(DRAFT))
    pipe = Pipeline(llm=FakeLLM(world.ev), ev=world.ev, bus=EventBus(echo=False))
    st = pipe.run(rfp)
    assert st["slides"] and st["rfp"].client == "Northwind Grocers"
    write_outputs(st, pipe, tmp_path, None, time.time())
    assert (tmp_path / "deck.pptx").exists() and "Northwind" in (tmp_path / "rfp.json").read_text()


def test_realism_ranges_follow_the_client_baseline(world):
    from horizon_rfp_agents.realism import assess

    shipped = {a.kpi_id: a for a in assess(load_rfp())}
    assert shipped["K-WASTE"].realistic_high == 9.75 and "carried over" not in shipped["K-WASTE"].rationale
    rfp, _ = build_rfp(BriefDraft.model_validate(DRAFT))
    got = {a.kpi_id: a for a in assess(rfp)}
    assert got["K-WASTE"].realistic_high == round(9.75 * 11 / 15, 2)  # money scales with the baseline
    assert got["K-OSA"].realistic_high == shipped["K-OSA"].realistic_high + 2  # rates shift by points
    assert "carried over" in got["K-WASTE"].rationale
