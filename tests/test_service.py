"""Event stream and HTTP API contract (offline: no model calls)."""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from horizon_rfp_agents import api as api_module
from horizon_rfp_agents.events import EventBus
from horizon_rfp_agents.graph import BRANCHES, EDGES, NODES


def test_event_bus_orders_and_persists(tmp_path):
    bus = EventBus(sink=tmp_path / "events.jsonl", echo=False)
    for i in range(3):
        bus.emit("log", "intake", f"m{i}")
    bus.close()
    on_disk = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [e["seq"] for e in on_disk] == [0, 1, 2]
    assert [e["msg"] for e in bus.follow(after=0)] == ["m1", "m2"]  # resume after a seen event


def test_event_bus_follow_receives_live_events():
    bus = EventBus(echo=False)
    got: list[str] = []

    def reader():
        got.extend(e["msg"] for e in bus.follow(heartbeat_s=0.05) if e)

    t = threading.Thread(target=reader)
    t.start()
    bus.emit("log", "qa", "first")
    bus.emit("log", "qa", "second")
    bus.close()
    t.join(timeout=2)
    assert got == ["first", "second"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api_module, "RUNS", tmp_path)
    monkeypatch.setattr("horizon_rfp_agents.service.RUNS", tmp_path)
    run = tmp_path / "20260101-000000-base"
    run.mkdir()
    events = [
        {"seq": 0, "ts": 1.0, "type": "run_start", "node": None, "msg": "start", "data": {}},
        {"seq": 1, "ts": 2.0, "type": "run_end", "node": None, "msg": "done", "data": {"status": "succeeded"}},
    ]
    (run / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    (run / "status.json").write_text(json.dumps({"id": run.name, "kind": "base", "status": "succeeded"}))
    (run / "slides.json").write_text("[]")
    return TestClient(api_module.app)


def test_graph_endpoint_matches_compiled_topology(client):
    g = client.get("/api/graph").json()
    assert [n["id"] for n in g["nodes"]] == NODES
    assert len(g["edges"]) == len(EDGES) + sum(len(t) for _, t in BRANCHES.values())


def test_finished_run_replays_events_then_eof(client):
    with client.stream("GET", "/api/runs/20260101-000000-base/events") as r:
        body = "".join(r.iter_text())
    assert "id: 0\nevent: run_start" in body and "id: 1\nevent: run_end" in body
    assert body.rstrip().endswith("event: eof\ndata: {}")


def test_last_event_id_resumes(client):
    with client.stream("GET", "/api/runs/20260101-000000-base/events", headers={"Last-Event-ID": "0"}) as r:
        body = "".join(r.iter_text())
    assert "event: run_start" not in body and "event: run_end" in body


def test_artefacts_are_allow_listed(client):
    assert client.get("/api/runs/20260101-000000-base/files/slides.json").status_code == 200
    assert client.get("/api/runs/20260101-000000-base/files/.env").status_code == 404
    assert client.get("/api/runs/..%2F..%2F/files/slides.json").status_code == 404


def test_deck_score_prefers_fewer_blocking_failures():
    from horizon_rfp_agents.graph import deck_score
    from horizon_rfp_agents.state import CritiqueIssue, GateResult

    ok = GateResult(gate="G6", name="n", passed=True)
    bad = GateResult(gate="G6", name="n", passed=False)
    major = CritiqueIssue(slide_id="S01", severity="major", check="c", problem="p", fix="f", owner="strategy")
    # A deck with two critique issues but clean gates beats one with a failed blocking gate.
    assert deck_score([ok], [major, major]) < deck_score([bad], [])
