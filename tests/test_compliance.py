"""Audit chain, compliance report, human approval gate, and the end-to-end replay contract."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from gateway_fakes import FakeProvider, make_llm
from horizon_rfp_agents import api as api_module
from horizon_rfp_agents.cli import main as cli_main
from horizon_rfp_agents.compliance import approval
from horizon_rfp_agents.compliance.audit import AuditLog, FileAuditStore, MemoryAuditStore, verify_records, verify_run
from horizon_rfp_agents.compliance.classification import DataClass, classify_source, effective_class, highest
from horizon_rfp_agents.compliance.register import build_report, write_report
from horizon_rfp_agents.compliance.runtime import begin_run, finish_run
from horizon_rfp_agents.config import CACHE_DIR, DEEPSEEK_FLASH


class Answer(BaseModel):
    answer: str


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in (
        "HORIZON_RESIDENCY",
        "HORIZON_TENANT",
        "HORIZON_AUDIT_KEY",
        "HORIZON_REQUIRE_APPROVAL",
        "LLM_GATEWAY_URL",
    ):
        monkeypatch.delenv(k, raising=False)


# ------------------------------------------------------------------ classification


def test_classification_defaults_and_ordering():
    assert classify_source("rfp") is DataClass.CONFIDENTIAL
    assert classify_source("client_upload") is DataClass.CONFIDENTIAL
    assert classify_source("evidence") is DataClass.PUBLIC
    assert classify_source("something-new") is DataClass.CONFIDENTIAL  # fail closed
    assert highest([DataClass.PUBLIC, DataClass.CONFIDENTIAL]) is DataClass.CONFIDENTIAL
    assert effective_class(DataClass.INTERNAL, residual_pii=2) is DataClass.PERSONAL
    assert DataClass.parse("Personal") is DataClass.PERSONAL
    with pytest.raises(ValueError):
        DataClass.parse("secret")


# ------------------------------------------------------------------ audit chain


def _chain(store, n=4, key=None):
    log = AuditLog(store, "r1", key=key)
    for i in range(n):
        log.append("llm_call", agent="qa", purpose=f"p{i}", usd=0.001 * i)
    return log


def test_chain_verifies_and_resumes(tmp_path):
    store = FileAuditStore(tmp_path)
    log = _chain(store)
    res = verify_records(store.read("r1"))
    assert res.ok and res.records == 4 and res.head == log.head
    AuditLog(store, "r1").append("human_review", decision="approved")  # a new writer continues the chain
    assert verify_records(store.read("r1")).ok


@pytest.mark.parametrize("attack", ["edit", "delete", "swap", "insert"])
def test_tampering_is_detected(tmp_path, attack):
    store = FileAuditStore(tmp_path)
    _chain(store)
    recs = store.read("r1")
    if attack == "edit":
        recs[1]["usd"] = 0.0
    elif attack == "delete":
        del recs[2]
    elif attack == "swap":
        recs[1], recs[2] = recs[2], recs[1]
    else:
        recs.insert(1, dict(recs[1]))
    res = verify_records(recs)
    assert not res.ok and res.errors


def test_truncation_detected_against_anchor(tmp_path):
    store = FileAuditStore(tmp_path)
    log = _chain(store)
    (tmp_path / "r1" / "compliance.json").write_text(json.dumps({"audit": {"records": 4, "head": log.head}}))
    assert verify_run(tmp_path / "r1").ok
    f = tmp_path / "r1" / "audit.jsonl"
    f.write_text("\n".join(f.read_text().splitlines()[:3]) + "\n")  # drop the last record: chain still links
    assert verify_records(store.read("r1")).ok
    assert not verify_run(tmp_path / "r1").ok  # ...but not against the anchored head


def test_keyed_chain_needs_the_key():
    store = MemoryAuditStore()
    _chain(store, key=b"k1")
    recs = store.read("r1")
    assert verify_records(recs, key=b"k1").ok
    assert not verify_records(recs, key=b"wrong").ok
    assert not verify_records(recs, key=None).ok


def test_cli_audit_verify_exit_code(tmp_path, capsys):
    store = FileAuditStore(tmp_path)
    _chain(store)
    cli_main(["audit", "verify", str(tmp_path / "r1")])
    assert json.loads(capsys.readouterr().out)["ok"] is True
    f = tmp_path / "r1" / "audit.jsonl"
    f.write_text(
        f.read_text().replace('"purpose":"p1"', '"purpose":"pX"').replace('"purpose": "p1"', '"purpose": "pX"')
    )
    with pytest.raises(SystemExit) as ei:
        cli_main(["audit", "verify", str(tmp_path / "r1")])
    assert ei.value.code == 1


def test_audit_records_hold_hashes_not_text(tmp_path):
    llm, _, sess = make_llm(tmp_path)
    llm.structured(
        agent="research",
        purpose="t",
        spec=DEEPSEEK_FLASH,
        system="s",
        user="secret plan for fatima@x.sa",
        schema=Answer,
    )
    rec = sess.audit.store.read("run-test")[-1]
    blob = json.dumps(rec)
    assert "secret plan" not in blob and "fatima" not in blob
    assert len(rec["prompt_sha256"]) == 64 and rec["redactions"] == {"EMAIL": 1}
    for field in (
        "tenant",
        "actor",
        "run_id",
        "agent",
        "purpose",
        "provider",
        "model",
        "region",
        "data_class",
        "usd",
        "decision",
        "prev",
        "hash",
    ):
        assert field in rec


# ------------------------------------------------------------------ compliance report


def test_report_from_session(tmp_path):
    llm, _, sess = make_llm(tmp_path, FakeProvider('{"answer": "[[EMAIL_1]]"}'))
    llm.structured(
        agent="research", purpose="issue_tree", spec=DEEPSEEK_FLASH, system="s", user="hi a@b.co", schema=Answer
    )
    r = build_report(sess, llm.policy, llm.ctx)
    assert r["schema"] == "horizon.compliance/v1"
    (m,) = r["models"]
    assert (m["endpoint"], m["region"], m["in_gcc"], m["live_calls"]) == ("deepseek", "CN", False, 1)
    assert m["purposes"] == ["issue_tree"]
    assert r["redaction"]["totals"] == {"EMAIL": 1}
    assert {f["code"] for f in r["findings"]} >= {"TRAINING_PROVIDER", "OUTSIDE_GCC", "NO_HUMAN_GATE"}
    assert r["slide"]["all_processing_in_gcc"] is False and r["slide"]["bullets"]
    assert r["audit"]["records"] == sess.audit.count
    write_report(tmp_path, r)
    assert "AI register" in (tmp_path / "compliance.md").read_text()


def test_report_for_gcc_run_is_clean(tmp_path):
    env = {"HUMAIN_BASE_URL": "https://humain.example/v1"}
    llm, _, sess = make_llm(tmp_path, env=env, residency="gcc", tenant="demo-ksa-grocer")
    llm.structured(
        agent="research", purpose="x", spec=DEEPSEEK_FLASH, system="s", user="u", schema=Answer, data_class="personal"
    )
    r = build_report(sess, llm.policy, llm.ctx)
    assert r["slide"]["all_processing_in_gcc"] is True
    assert r["data"]["personal_data_sent_to_models"] is True
    pdpl = next(f for f in r["frameworks"] if f["requirement"].startswith("No cross-border"))
    assert pdpl["status"] == "met"  # personal data processed in the tenant's home country only
    assert not {"TRAINING_PROVIDER", "OUTSIDE_GCC"} & {f["code"] for f in r["findings"]}


# ------------------------------------------------------------------ approval gate + API


@pytest.fixture
def awaiting_run(tmp_path, monkeypatch):
    monkeypatch.setattr(api_module, "RUNS", tmp_path)
    monkeypatch.setattr("horizon_rfp_agents.service.RUNS", tmp_path)
    d = tmp_path / "20260101-000000-base"
    d.mkdir()
    sess = begin_run(d.name, d, require_approval=True)
    llm, _, _ = make_llm(tmp_path / "llm")
    report = finish_run(sess, llm, d, "succeeded")
    assert report["human_review"]["status"] == "awaiting_approval"
    (d / "status.json").write_text(json.dumps({"id": d.name, "kind": "base", "status": "awaiting_approval"}))
    (d / "deck.pptx").write_bytes(b"pptx")
    return d, TestClient(api_module.app)


def test_approval_flow(awaiting_run):
    d, client = awaiting_run
    rid = d.name
    assert client.get(f"/api/runs/{rid}/files/deck.pptx").status_code == 409  # withheld
    assert client.get(f"/api/runs/{rid}/compliance").json()["human_review"]["status"] == "awaiting_approval"
    assert client.post(f"/api/runs/{rid}/approve", json={"reviewer": " "}).status_code == 422
    r = client.post(f"/api/runs/{rid}/approve", json={"reviewer": "Partner A", "note": "ok"})
    assert r.status_code == 200 and r.json()["approval"]["status"] == "approved"
    assert r.json()["run"]["status"] == "succeeded"
    assert client.get(f"/api/runs/{rid}/files/deck.pptx").status_code == 200
    assert client.post(f"/api/runs/{rid}/reject", json={"reviewer": "B"}).status_code == 409  # already decided
    comp = client.get(f"/api/runs/{rid}/compliance").json()
    assert comp["human_review"]["reviewer"] == "Partner A" and comp["slide"]["human_review"] == "approved"
    v = client.get(f"/api/runs/{rid}/audit/verify").json()
    assert v["ok"] and v["records"] == comp["audit"]["records"] + 1  # the decision is chained after the anchor
    assert json.loads((d / "audit.jsonl").read_text().splitlines()[-1])["event"] == "human_review"


def test_reject_flow(awaiting_run):
    d, client = awaiting_run
    r = client.post(f"/api/runs/{d.name}/reject", json={"reviewer": "Partner A", "note": "numbers unclear"})
    assert r.json()["run"]["status"] == "rejected"
    assert client.get(f"/api/runs/{d.name}/files/deck.pptx").status_code == 409
    assert approval.state(d)["note"] == "numbers unclear"


def test_runs_without_gate_are_released(tmp_path):
    assert approval.is_released(tmp_path)
    with pytest.raises(approval.ApprovalError):
        approval.decide(tmp_path, "approve", "someone")


# ------------------------------------------------------------------ end to end: recorded run still replays


@pytest.mark.skipif(not (CACHE_DIR / "llm_cache.sqlite").exists(), reason="no recorded cache")
def test_recorded_run_replays_fully_through_the_compliance_layer(tmp_path, monkeypatch):
    """Byte-identical prompts: every call of the shipped recording must still hit the cache."""
    from horizon_rfp_agents.events import EventBus
    from horizon_rfp_agents.rfp import load_rfp
    from horizon_rfp_agents.service import Run, execute

    monkeypatch.setattr("horizon_rfp_agents.service.RUNS", tmp_path)
    cache = tmp_path / "llm_cache.sqlite"
    shutil.copy(CACHE_DIR / "llm_cache.sqlite", cache)  # never touch the shipped recording
    monkeypatch.setattr("horizon_rfp_agents.llm.CACHE_DIR", tmp_path)
    monkeypatch.setattr("horizon_rfp_agents.report.shutil.which", lambda _n: None)  # skip PDF export
    d = tmp_path / "replay-run"
    run = Run(id=d.name, dir=d, kind="base", mode="replay", bus=EventBus(sink=d / "events.jsonl", echo=False))
    man = execute(run, load_rfp())
    assert man["cost"]["calls"] > 0 and man["cost"]["cache_hits"] == man["cost"]["calls"]
    comp = json.loads((d / "compliance.json").read_text())
    assert comp["policy"]["violations"] == 0 and comp["redaction"]["totals"] == {}
    assert verify_run(d).ok
    assert run.status == "succeeded"


def test_paths_are_confined(tmp_path):
    with pytest.raises(ValueError):
        FileAuditStore(tmp_path).append("../escape", {"x": 1})
    assert not (Path(tmp_path).parent / "escape").exists()
