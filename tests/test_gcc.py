"""GCC evidence pack, region preference, regional benchmarks and Hijri seasonality."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from datetime import date

import yaml

from horizon_rfp_agents.config import DATA
from horizon_rfp_agents.evidence import EvidencePack, region_rank
from horizon_rfp_agents.facts import build_facts
from horizon_rfp_agents.realism import assess, load_ranges
from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.seasonality import (
    annual_drift_days,
    ramadan_start,
    season,
    seasonality_facts,
    seasons_from,
)

EV = DATA / "evidence"


def _verifier():
    spec = importlib.util.spec_from_file_location("verify_quotes", EV / "verify_quotes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_gcc_items_present_and_quotes_verify():
    v = _verifier()
    items = [i for i in yaml.safe_load((EV / "evidence.yaml").read_text()) if str(i["id"]).startswith("GCC-")]
    assert 15 <= len(items) <= 25
    cache: dict = {}
    bad = {i["id"]: v.check_item(i, cache) for i in items if v.check_item(i, cache)}
    assert not bad, bad


def test_verify_script_passes_whole_pack():
    r = subprocess.run([sys.executable, str(EV / "verify_quotes.py")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-500:]


def test_region_rank():
    assert region_rank("Saudi Arabia (Al Othaim)", "GCC") == 2
    assert region_rank("UAE and Saudi Arabia (Spinneys)", "GCC") == 2
    assert region_rank("Global (applies to GCC)", "GCC") == 1  # global statement, not regional evidence
    assert region_rank("Worldwide", "GCC") == 1
    assert region_rank("US", "GCC") == 0
    assert region_rank("Saudi Arabia", None) == 0


def test_evidence_prefers_region_and_keeps_default_order():
    ev = EvidencePack()
    plain = ev.by_topics(["margin"])
    assert plain == ev.by_topics(["margin"], region=None)
    pref = ev.by_topics(["margin"], region="GCC")
    assert {e.id for e in pref} == {e.id for e in plain}
    ranks = [region_rank(e.geography, "GCC") for e in pref]
    assert ranks == sorted(ranks, reverse=True) and ranks[0] == 2
    assert all(region_rank(e.geography, "GCC") == 2 for e in pref[:3])
    hits = ev.search("grocery margin gross", k=5, region="GCC")
    assert hits and region_rank(hits[0].geography, "GCC") == 2


def test_gcc_rfp_uses_regional_ranges_with_global_fallback_labelled():
    base = {a.kpi_id: a for a in assess(load_rfp())}
    assert all(a.range_geography == "Global" for a in base.values())
    rfp = load_rfp(DATA / "rfp" / "horizon_gcc.yaml")
    assert rfp.region == "GCC"
    gcc = {a.kpi_id: a for a in assess(rfp)}
    assert gcc["K-REV"].range_geography == "GCC"
    assert gcc["K-REV"].realistic_high > base["K-REV"].realistic_high
    for kid in ("K-FA", "K-OSA", "K-OTD", "K-GM"):
        assert gcc[kid].range_geography == "Global"
        assert (gcc[kid].realistic_low, gcc[kid].realistic_high) == (base[kid].realistic_low, base[kid].realistic_high)
        assert "no GCC-specific range" in gcc[kid].rationale
    ev = EvidencePack()
    for a in gcc.values():
        assert all(i in ev for i in a.evidence_ids)


def test_ranges_without_region_unchanged():
    assert load_ranges()["K-REV"]["high"] == 565.4
    assert load_ranges(region="GCC")["K-REV"]["geography"] == "GCC"


def test_seasonality_known_dates():
    assert ramadan_start(2025) == date(2025, 3, 1)
    assert ramadan_start(2026) == date(2026, 2, 18)
    s = season(1448)
    assert s.ramadan_start == date(2027, 2, 8)
    assert s.eid_fitr_start == date(2027, 3, 9)
    assert s.eid_adha_start == date(2027, 5, 16)
    assert s.prep_start == date(2026, 12, 14)  # 8 weeks before
    assert season(1447).eid_adha_start == date(2026, 5, 27)


def test_seasonality_window_and_drift():
    ss = seasons_from(date(2026, 12, 6), 3)
    assert [x.ramadan_start.year for x in ss] == [2027, 2028, 2029]
    assert all(10 <= annual_drift_days(x.ramadan_start) <= 12 for x in ss)
    f = {x["key"]: x for x in seasonality_facts(date(2026, 12, 6))}
    assert f["season.ramadan_2027.start"]["value"] == "2027-02-08"
    assert f["season.ramadan_drift_days"]["value"] in (10, 11, 12)
    assert "Umm al-Qura" in f["season.ramadan_2027.start"]["description"]


def test_region_rfp_gets_seasonality_facts_only_when_region_set():
    from horizon_rfp_agents.business_case import BusinessCase

    ev = EvidencePack()
    plain = load_rfp()
    f0 = build_facts(plain, ev, BusinessCase(plain).run(), assess(plain))
    assert not any(k.startswith("season.") for k in f0)
    rfp = load_rfp(DATA / "rfp" / "horizon_gcc.yaml")
    f1 = build_facts(rfp, ev, BusinessCase(rfp).run(), assess(rfp))
    assert any(k.startswith("season.ramadan_") and k.endswith(".start") for k in f1)
    assert all(f1[k].provenance == "config" for k in f1 if k.startswith("season."))
