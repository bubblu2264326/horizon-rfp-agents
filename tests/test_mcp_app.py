"""The MCP server: tools, MCP Apps metadata, the ui:// view, payloads and text fallbacks, against a fake API."""

from __future__ import annotations

import json
import re
from pathlib import Path

import anyio
import httpx
import pytest
from mcp.client.client import Client

from horizon_rfp_agents.mcp_app.server import VIEW_URI, Horizon, build_server

RUN_ID = "20261207-134136-base"
RUN = Path(__file__).resolve().parents[1] / "runs" / RUN_ID
pytestmark = pytest.mark.skipif(not (RUN / "facts.json").exists(), reason="submission run not present")

SUMMARY = {"headline": "Fund $2.27M now", "ask": "Fund $2.27M now.", "gates_passed": 18, "gates_total": 23,
           "qa_rounds": 5, "open_issues": 15, "usd_paid": 0.77, "llm_calls": 235}  # fmt: skip
EVENTS = [
    {"seq": 0, "type": "run_start", "node": None, "msg": "base run"},
    {"seq": 1, "type": "node_start", "node": "qa", "msg": None},
    {"seq": 2, "type": "log", "node": "qa", "msg": "round 1: 14/23 gates passed; failed ['G13']"},
]


def fake_api(calls: list[tuple[str, str, dict]]) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else {}
        calls.append((req.method, req.url.path, body))
        p = req.url.path
        run = {"id": RUN_ID, "status": "succeeded", "kind": "base", "mode": "live", "created": 1.0, "summary": SUMMARY}
        if p == "/api/runs" and req.method == "GET":
            return httpx.Response(200, json=[run])
        if p == "/api/runs" and req.method == "POST":
            return httpx.Response(202, json={"run": {**run, "id": "new-run", "status": "queued", "summary": None}})
        if p == "/api/rfp":
            return httpx.Response(200, json=json.loads((RUN / "rfp.json").read_text()))
        if p == "/api/intake":
            draft = {"client": "Northwind", "sector": "Grocery retail", "kpis": [], "scope": []}
            return httpx.Response(200, json={"draft": draft, "rfp": {"client": "Northwind"}, "check": {"blocking": []}})
        if p.endswith("/events"):
            sse = "".join(f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in EVENTS)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        m = re.fullmatch(r"/api/runs/([^/]+)/files/(.+)", p)
        if m:
            f = RUN / m.group(2)
            return httpx.Response(200, content=f.read_bytes()) if f.exists() else httpx.Response(404, json={})
        if re.fullmatch(r"/api/runs/[^/]+/(approve|reject)", p):
            return httpx.Response(200, json={"ok": True})
        if re.fullmatch(r"/api/runs/[^/]+", p):
            rid = p.rsplit("/", 1)[1]
            return httpx.Response(
                200, json={**run, "id": rid, "status": "running" if rid == "new-run" else "succeeded"}
            )
        return httpx.Response(404, json={"detail": p})

    return httpx.MockTransport(handler)


@pytest.fixture
def server():
    calls: list[tuple[str, str, dict]] = []
    h = Horizon(base="http://api.test", key="", console="http://console.test")
    h.http = httpx.Client(base_url="http://api.test", transport=fake_api(calls))
    return build_server(h), calls


def run(coro_fn):
    return anyio.run(coro_fn)


def test_tools_carry_mcp_apps_metadata(server):
    srv, _ = server

    async def go():
        async with Client(srv) as c:
            return (await c.list_tools()).tools, (await c.list_resources()).resources, await c.read_resource(VIEW_URI)

    tools, resources, view = run(go)
    by = {t.name: t for t in tools}
    model = {"horizon_studio", "show_proposal", "read_client_brief", "generate_proposal", "review_proposal"}
    assert model <= set(by)
    for n in model:
        assert by[n].meta["ui"]["resourceUri"] == VIEW_URI
        assert "visibility" not in by[n].meta["ui"]  # default: model and app
    for n in ("proposal_progress", "proposal_data", "studio_data"):
        assert by[n].meta["ui"]["visibility"] == ["app"]  # hidden from the model, callable by the view
    assert by["show_proposal"].annotations.read_only_hint is True
    assert by["generate_proposal"].annotations.read_only_hint is False
    assert [(r.uri, r.mime_type) for r in resources] == [(VIEW_URI, "text/html;profile=mcp-app")]
    html = view.contents[0].text
    assert "ui/initialize" in html and "ui/notifications/tool-result" in html and "tools/call" in html
    assert not re.search(r"""(src|href)=["']https?://""", html), "the view is self-contained"


def test_show_proposal_payload_and_text_fallback(server):
    srv, _ = server

    async def go():
        async with Client(srv) as c:
            return await c.call_tool("show_proposal", {"run_id": RUN_ID})

    r = run(go)
    text, d = r.content[0].text, r.structured_content
    assert d["view"] == "proposal" and d["headline"] == SUMMARY["headline"]
    facts = json.loads((RUN / "facts.json").read_text())
    assert d["money"]["runrate"] == facts["bc.runrate_y3"]["display"]
    assert d["funding"]["now"] == facts["bc.g0_y1"]["display"]
    assert len(d["kpis"]) == 8 and all(k["verdict"] for k in d["kpis"])
    kept = json.loads((RUN / "manifest.json").read_text())["kept_round"]
    rounds = json.loads((RUN / "gates.json").read_text())
    assert [g["id"] for g in d["gates"]] == [g["gate"] for g in rounds[kept - 1]]
    assert d["links"]["story"] == f"http://console.test/api/runs/{RUN_ID}/files/story.html"
    # text-only hosts get the decision, the money and the quality in words
    for s in (facts["bc.runrate_y3"]["display"], facts["bc.g1_total"]["display"], "18/23 checks"):
        assert s in text


def test_generate_demo_uses_replay_and_returns_progress(server):
    srv, calls = server

    async def go():
        async with Client(srv) as c:
            return await c.call_tool("generate_proposal", {"mode": "demo"})

    r = run(go)
    post = [b for m, p, b in calls if m == "POST" and p == "/api/runs"]
    assert post == [{"mode": "replay"}]
    d = r.structured_content
    assert d["view"] == "progress" and d["run"]["id"] == "new-run" and not d["done"]
    assert d["rounds"] == [{"round": 1, "passed": 14, "total": 23}] and d["after"] == 2


def test_client_brief_flows_into_a_live_run(server):
    srv, calls = server

    async def go():
        async with Client(srv) as c:
            b = await c.call_tool("read_client_brief", {"brief": "Northwind Grocers wants..."})
            bid = b.structured_content["brief_id"]
            demo = await c.call_tool("generate_proposal", {"mode": "demo", "brief_id": bid})
            live = await c.call_tool("generate_proposal", {"mode": "live", "brief_id": bid})
            return b, demo, live

    b, demo, live = run(go)
    assert b.structured_content["view"] == "brief" and b.structured_content["brief_id"].startswith("brief-")
    assert demo.is_error  # a client's own brief has no recorded answers
    assert not live.is_error
    post = [b for m, p, b in calls if m == "POST" and p == "/api/runs"]
    assert post == [{"mode": "live", "rfp": {"client": "Northwind"}}]


def test_review_posts_the_decision(server):
    srv, calls = server

    async def go():
        async with Client(srv) as c:
            return await c.call_tool(
                "review_proposal", {"run_id": RUN_ID, "decision": "approve", "reviewer": "A. Partner"}
            )

    r = run(go)
    assert ("POST", f"/api/runs/{RUN_ID}/approve", {"reviewer": "A. Partner", "note": ""}) in calls
    assert r.content[0].text.startswith(f"Proposal {RUN_ID} approved by A. Partner")
