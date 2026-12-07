"""Mandate (the proposal studio) as an MCP server, with interactive views inside the chat (MCP Apps).

Connect it to Claude, ChatGPT or any MCP client and the proposal team works from the conversation: read a
client's brief, start a proposal, watch the agents work, explore the result and release it. Hosts that support
MCP Apps (``io.modelcontextprotocol/ui``) render each result as a live view (charts, the funding path, the quality
checks, a progress tracker); every tool also returns a plain-text answer, so text-only clients work too.

The server is a thin, stateless client of the Horizon HTTP API (``HORIZON_API_URL``, optional ``HORIZON_API_KEY``
for the tenant), so it inherits tenancy, the approval gate, residency policy and the audit log. It never holds a
model key itself.

    horizon mcp                      # stdio (Claude Desktop, Claude Code, local clients)
    horizon mcp --http --port 8765   # Streamable HTTP at http://host:8765/mcp (claude.ai / ChatGPT connectors)
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations

VIEW_URI = "ui://mandate/studio.html"
VIEW_FILE = Path(__file__).with_name("view.html")
ICON = "data:image/svg+xml;base64," + base64.b64encode(Path(__file__).with_name("icon.svg").read_bytes()).decode()

INSTRUCTIONS = """Mandate is a proposal studio: it turns a client's RFP or brief into a CEO-ready consulting proposal.
Three agents (Research, Strategy, QA) research the brief, build a business case in code, write a 10-15 slide deck
and review it against ~23 quality checks; a named reviewer releases it.

Typical flow: mandate_studio (what this is + recent proposals) -> read_client_brief (paste the brief; shows what
was understood and what is missing) -> generate_proposal (ALWAYS confirm with the user before mode="live": it
spends model credit, about $0.50-$1, and takes ~20 minutes; mode="demo" replays the sample brief for free) ->
show_proposal (decision, targets, money, quality) -> review_proposal (approve/reject; only when the user says so).
Never invent figures: quote the numbers the tools return."""


# ----------------------------------------------------------------------------- API client
class Horizon:
    """Minimal client of the Horizon HTTP API."""

    def __init__(self, base: str | None = None, key: str | None = None, console: str | None = None):
        self.base = (base or os.environ.get("HORIZON_API_URL", "http://127.0.0.1:8000")).rstrip("/")
        self.console = (console or os.environ.get("HORIZON_CONSOLE_URL", "http://localhost:3000")).rstrip("/")
        key = key if key is not None else os.environ.get("HORIZON_API_KEY", "")
        self.http = httpx.Client(base_url=self.base, headers={"X-API-Key": key} if key else {}, timeout=60)

    def get(self, path: str) -> Any:
        r = self.http.get(path)
        _raise(r)
        return r.json()

    def post(self, path: str, body: dict[str, Any], timeout: float = 60) -> Any:
        r = self.http.post(path, json=body, timeout=timeout)
        _raise(r)
        return r.json()

    def file(self, rid: str, name: str) -> Any | None:
        r = self.http.get(f"/api/runs/{rid}/files/{name}")
        if r.status_code in (404, 409):
            return None
        _raise(r)
        return r.json()

    def status(self, rid: str, name: str) -> int:
        with self.http.stream("GET", f"/api/runs/{rid}/files/{name}") as r:
            return r.status_code

    def events(self, rid: str, after: int, budget_s: float = 1.2) -> list[dict[str, Any]]:
        """Events with seq > after: replayed from the SSE stream, reading for at most `budget_s` seconds."""
        out: list[dict[str, Any]] = []
        headers = {"Last-Event-ID": str(after)} if after >= 0 else {}
        deadline = time.monotonic() + budget_s
        try:
            with self.http.stream(
                "GET", f"/api/runs/{rid}/events", headers=headers, timeout=httpx.Timeout(budget_s + 1, read=budget_s)
            ) as r:
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        ev = json.loads(line[5:].strip())
                        if ev.get("seq", -1) > after:
                            out.append(ev)
                    if time.monotonic() > deadline:
                        break
        except (httpx.ReadTimeout, httpx.RemoteProtocolError):
            pass
        return out

    def link(self, rid: str | None = None, name: str | None = None) -> str:
        if rid and name:
            return f"{self.console}/api/runs/{rid}/files/{name}"
        return f"{self.console}/runs/{rid}" if rid else self.console


def _raise(r: httpx.Response) -> None:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise RuntimeError(f"Horizon API {r.status_code}: {detail}")


# ----------------------------------------------------------------------------- payloads (what the view renders)
_KPI_KEYS = {"K-REV": "rev", "K-GM": "gm", "K-WASTE": "waste", "K-LOST": "lost", "K-INV": "inv", "K-FA": "fa"}
_KPI_KEYS |= {"K-OSA": "osa", "K-OTD": "otd"}
_LEVER = {
    "L1": "Less fresh waste",
    "L2": "Fewer empty shelves",
    "L3H": "Lower holding cost",
    "L4": "Store ordering time",
}
_ROUND = re.compile(r"round (\d+): (\d+)/(\d+) gates passed")


def _fv(facts: dict[str, Any], key: str) -> Any:
    f = facts.get(key)
    return f.get("value") if f else None


def _fd(facts: dict[str, Any], key: str) -> str | None:
    f = facts.get(key)
    return f.get("display") if f else None


def _kept_round(gates: list[Any], passed: int | None, kept: int | None = None) -> list[dict[str, Any]]:
    """gates.json holds one list per QA round; show the round whose deck was kept (the manifest's kept_round, else
    the last round whose pass count matches the summary)."""
    if not gates or isinstance(gates[0], dict):
        return gates
    if kept and 1 <= kept <= len(gates):
        return gates[kept - 1]
    for rnd in reversed(gates):
        if passed is None or sum(1 for g in rnd if g.get("passed")) == passed:
            return rnd
    return gates[-1]


def proposal_payload(h: Horizon, rid: str) -> dict[str, Any]:
    run = h.get(f"/api/runs/{rid}")
    s = run.get("summary") or {}
    facts = h.file(rid, "facts.json") or {}
    rfp = h.file(rid, "rfp.json") or {}
    bc = h.file(rid, "business_case.json") or {}
    kept = (h.file(rid, "manifest.json") or {}).get("kept_round")
    gates = _kept_round(h.file(rid, "gates.json") or [], s.get("gates_passed"), kept)
    cost = (h.file(rid, "cost.json") or {}).get("summary", {})

    kpis = []
    for k in rfp.get("kpis", []):
        key = _KPI_KEYS.get(k.get("id", ""), k.get("id", "").split("-", 1)[-1].lower())
        rng = _fv(facts, f"real.{key}.range")
        kpis.append(
            {
                "name": k.get("name"),
                "unit": k.get("unit"),
                "today": k.get("today"),
                "target": k.get("target"),
                "better": k.get("better", "higher"),
                "lo": rng[0] if isinstance(rng, list) else None,
                "hi": rng[1] if isinstance(rng, list) else None,
                "today_d": _fd(facts, f"kpi.{key}.today"),
                "target_d": _fd(facts, f"kpi.{key}.target"),
                "range_d": _fd(facts, f"real.{key}.range"),
                "verdict": _fd(facts, f"real.{key}.verdict"),
            }
        )

    names = {lv["id"]: lv["name"] for lv in bc.get("levers", [])}
    levers = []
    for key in facts:
        m = re.fullmatch(r"lv\.(\w+)\.y3", key)
        if m:
            lid = m.group(1)
            levers.append(
                {
                    "id": lid,
                    "name": _LEVER.get(lid) or re.split(r"\s[(\-]", names.get(lid, lid))[0],
                    "v": _fd(facts, key),
                    "n": _fv(facts, key) or 0,
                }
            )
    levers.sort(key=lambda x: -x["n"])
    scen = {
        sc: {
            "cash": _fv(facts, f"bc.{sc}.npv_cash"),
            "pl": _fv(facts, f"bc.{sc}.npv_pl"),
            "cash_d": _fd(facts, f"bc.{sc}.npv_cash"),
            "pl_d": _fd(facts, f"bc.{sc}.npv_pl"),
            "runrate_d": _fd(facts, f"bc.{sc}.runrate_y3"),
        }
        for sc in ("low", "base", "high")
    }
    money = {
        "runrate": _fd(facts, "bc.runrate_y3"),
        "levers": levers,
        "cash": _fd(facts, "bc.wc_total"),
        "cost": _fd(facts, "bc.cost_total"),
        "cost_n": _fv(facts, "bc.cost_total"),
        "cap": _fd(facts, "c.budget_cap"),
        "cap_n": _fv(facts, "c.budget_cap"),
        "headroom": _fd(facts, "bc.headroom"),
        "payback_cash": _fd(facts, "bc.payback_cash"),
        "payback_pl": _fd(facts, "bc.payback_pl"),
        "roi_cash": _fd(facts, "bc.roi_cash"),
        "scenarios": scen,
        "years": [{"y": i, "cost": _fv(facts, f"bc.cost_y{i}"), "pl": _fv(facts, f"bc.pl_y{i}")} for i in (1, 2, 3)],
    }
    funding = {
        "now": _fd(facts, "bc.g0_y1"),
        "start_total": _fd(facts, "bc.g0_total"),
        "after": _fd(facts, "bc.g1_total"),
        "after_y1": _fd(facts, "bc.g1_y1"),
        "months": _fd(facts, "c.months"),
        "ramadan": _fd(facts, "season.ramadan_2027.start"),
    }
    gate_rows = [
        {
            "id": g.get("gate"),
            "name": g.get("name"),
            "passed": bool(g.get("passed")),
            "blocking": bool(g.get("blocking")),
            "kind": g.get("kind"),
            "details": g.get("details", ""),
            "issues": [
                {"slide": i.get("slide_id"), "problem": (i.get("problem") or "")[:280], "severity": i.get("severity")}
                for i in (g.get("issues") or [])[:4]
            ],
        }
        for g in gates
    ]
    released = h.status(rid, "deck.html") == 200
    return {
        "view": "proposal",
        "run": {k: run.get(k) for k in ("id", "status", "kind", "mode", "created", "finished")},
        "client": rfp.get("client"),
        "sector": (rfp.get("profile") or {}).get("sector"),
        "region": rfp.get("region"),
        "headline": s.get("headline"),
        "ask": s.get("ask"),
        "summary": {
            k: s.get(k)
            for k in (
                "qa_rounds",
                "gates_passed",
                "gates_total",
                "open_issues",
                "usd_paid",
                "llm_calls",
                "wall_clock_s",
            )
        },
        "calls": {"fallbacks": cost.get("fallbacks"), "cache_hits": cost.get("cache_hits")},
        "compliance": s.get("compliance") or {},
        "kpis": kpis,
        "money": money,
        "funding": funding,
        "gates": gate_rows,
        "released": released,
        "links": {
            "console": h.link(rid),
            "deck": h.link(rid, "deck.html"),
            "story": h.link(rid, "story.html"),
            "pptx": h.link(rid, "deck.pptx"),
        },
    }


def proposal_text(p: dict[str, Any]) -> str:
    s, m, f = p["summary"], p["money"], p["funding"]
    verdicts = ", ".join(f"{k['name']}: {k['verdict']} ({k['range_d']})" for k in p["kpis"] if k.get("verdict"))
    lines = [
        f"Proposal {p['run']['id']} for {p.get('client')} ({p['run']['status']}).",
        f"Recommendation: {p.get('headline')}",
        f"Ask: {p.get('ask')}",
        f"Money (base case): {m.get('runrate')} a year of recurring profit by year 3; {m.get('cash')} one-off cash "
        f"from inventory; investment {m.get('cost')} against a {m.get('cap')} cap ({m.get('headroom')} headroom); "
        f"payback {m.get('payback_cash')} incl. inventory cash, {m.get('payback_pl')} on profit only.",
        f"Funding: {f.get('now')} now; {f.get('after')} released only after the pilot readout.",
        f"Targets vs evidence: {verdicts}.",
        f"Quality: {s.get('gates_passed')}/{s.get('gates_total')} checks passed after {s.get('qa_rounds')} review "
        f"rounds; {s.get('open_issues')} issues disclosed. Model cost ${s.get('usd_paid')}.",
        f"Deck: {p['links']['deck']}  Walkthrough: {p['links']['story']}"
        + ("" if p.get("released") else " (withheld until a reviewer approves)"),
    ]
    return "\n".join(lines)


def home_payload(h: Horizon) -> dict[str, Any]:
    runs = h.get("/api/runs")[:12]
    cards = []
    for r in runs:
        s = r.get("summary") or {}
        cards.append(
            {
                "id": r["id"],
                "status": r["status"],
                "kind": r.get("kind"),
                "mode": r.get("mode"),
                "created": r.get("created"),
                "headline": s.get("headline"),
                "gates_passed": s.get("gates_passed"),
                "gates_total": s.get("gates_total"),
                "usd": s.get("usd_paid"),
                "rounds": s.get("qa_rounds"),
            }
        )
    sample = h.get("/api/rfp")
    return {
        "view": "home",
        "runs": cards,
        "sample": {"client": sample.get("client"), "region": sample.get("region"), "kpis": len(sample.get("kpis", []))},
        "console": h.console,
    }


def progress_payload(h: Horizon, rid: str, after: int = -1) -> dict[str, Any]:
    run = h.get(f"/api/runs/{rid}")
    evs = h.events(rid, after, budget_s=0.3 if run["status"] in _DONE else 1.2)
    rounds, items = [], []
    for e in evs:
        msg = e.get("msg") or ""
        m = _ROUND.search(msg)
        if m:
            rounds.append({"round": int(m.group(1)), "passed": int(m.group(2)), "total": int(m.group(3))})
        if e.get("type") in ("log", "node_start", "node_end", "run_end", "error", "compliance") and (
            msg or e.get("type") == "node_start"
        ):
            items.append({"seq": e["seq"], "ts": e.get("ts"), "type": e["type"], "node": e.get("node"), "msg": msg})
    last = max((e["seq"] for e in evs), default=after)
    return {
        "view": "progress",
        "run": {k: run.get(k) for k in ("id", "status", "kind", "mode", "created", "started", "finished", "error")},
        "summary": run.get("summary") or {},
        "events": items[-60:],
        "rounds": rounds,
        "after": last,
        "done": run["status"] in _DONE,
        "links": {"console": h.link(rid)},
    }


_DONE = {"succeeded", "failed", "cancelled", "awaiting_approval", "rejected"}


# ----------------------------------------------------------------------------- server
def _result(text: str, data: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=data)


def build_server(h: Horizon | None = None) -> MCPServer:
    h = h or Horizon()
    briefs: dict[str, dict[str, Any]] = {}  # brief_id -> RFP dict, for generate_proposal (per server process)
    apps = Apps()
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @apps.tool(
        resource_uri=VIEW_URI,
        title="Mandate studio",
        description="What Mandate (the proposal studio) is, how it works, and the latest proposals with their status, "
        "quality score and cost. Start here.",
        annotations=ro,
    )
    def mandate_studio() -> CallToolResult:
        p = home_payload(h)
        lines = [
            "Mandate: paste a client's RFP or brief; three agents (Research, Strategy, QA) research "
            "it, model the business case in code, write a CEO-ready deck and check it; a named reviewer releases it.",
            f"Sample brief available: {p['sample']['client']} ({p['sample']['region']}).",
            "Recent proposals:",
        ] + [
            f"- {r['id']} [{r['status']}] {r.get('headline') or ''} "
            f"({r.get('gates_passed')}/{r.get('gates_total')} checks, ${r.get('usd')})"
            for r in p["runs"]
        ]
        return _result("\n".join(lines), p)

    @apps.tool(
        resource_uri=VIEW_URI,
        title="Show a proposal",
        description="Open a finished proposal as an interactive dashboard: the recommendation and funding path, the "
        "client's targets against the evidence, the money (levers, scenarios, investment vs cap) and the quality "
        "checks. Omit run_id for the most recent successful proposal.",
        annotations=ro,
    )
    def show_proposal(run_id: str | None = None) -> CallToolResult:
        rid = run_id or _latest(h)
        p = proposal_payload(h, rid)
        return _result(proposal_text(p), p)

    @apps.tool(
        resource_uri=VIEW_URI,
        title="Read a client brief",
        description="Read a client's RFP or brief (pasted text) into a structured proposal brief: client, KPIs today "
        "and target, scope, budget, timeline and hard constraints. Lists what is missing instead of guessing. Uses "
        "one small model call. Returns a brief_id for generate_proposal.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    def read_client_brief(brief: str) -> CallToolResult:
        r = h.post("/api/intake", {"text": brief}, timeout=180)
        bid = None
        if r.get("rfp"):
            bid = "brief-" + secrets.token_hex(4)
            briefs[bid] = r["rfp"]
        chk, d = r.get("check", {}), r.get("draft", {})
        data = {"view": "brief", "brief_id": bid, "draft": d, "check": chk}
        text = (
            f"Read the brief for {d.get('client') or 'an unnamed client'} ({d.get('sector') or 'sector not stated'}). "
            f"{len(d.get('kpis', []))} KPIs, {len(d.get('scope', []))} scope items. "
            + (f"Ready to generate (brief_id {bid}). " if bid else "Not ready yet. ")
            + (f"Must fill in: {'; '.join(chk.get('blocking', []))}. " if chk.get("blocking") else "")
            + (f"Weaker without: {'; '.join(chk.get('warnings', []))}." if chk.get("warnings") else "")
        )
        return _result(text, data)

    @apps.tool(
        resource_uri=VIEW_URI,
        title="Generate a proposal",
        description="Start the three agents on a brief and show live progress. mode='demo' replays the sample brief "
        "from recorded answers: free, about a minute. mode='live' calls the models: costs about $0.50-$1 and takes "
        "about 20 minutes - ask the user to confirm first. Pass brief_id from read_client_brief for a client's own "
        "brief (live only); omit it for the sample brief. require_review withholds the deck until someone approves.",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    )
    def generate_proposal(
        mode: Literal["demo", "live"] = "demo", brief_id: str | None = None, require_review: bool = False
    ) -> CallToolResult:
        body: dict[str, Any] = {"mode": "replay" if mode == "demo" else "live"}
        if require_review:
            body["require_approval"] = True
        if brief_id:
            if brief_id not in briefs:
                raise ValueError(f"unknown brief_id {brief_id}; read the brief again with read_client_brief")
            if mode == "demo":
                raise ValueError("a client's own brief has no recorded answers; use mode='live' (confirm cost first)")
            body["rfp"] = briefs[brief_id]
        run = h.post("/api/runs", body)["run"]
        p = progress_payload(h, run["id"])
        return _result(
            f"Started proposal {run['id']} ({mode}). Progress is shown live; call show_proposal with this run_id when "
            "it finishes.",
            p,
        )

    @apps.tool(
        resource_uri=VIEW_URI,
        title="Release or reject a proposal",
        description="The human release gate: approve or reject a proposal that is awaiting review. Only call when the "
        "user explicitly decides, and pass their name as reviewer.",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )
    def review_proposal(
        run_id: str, decision: Literal["approve", "reject"], reviewer: str, note: str = ""
    ) -> CallToolResult:
        h.post(f"/api/runs/{run_id}/{decision}", {"reviewer": reviewer, "note": note})
        p = proposal_payload(h, run_id)
        return _result(f"Proposal {run_id} {decision}d by {reviewer}.\n" + proposal_text(p), p)

    # app-only: the view refreshes itself without the model
    @apps.tool(
        resource_uri=VIEW_URI,
        visibility=["app"],
        description="Progress of a running proposal since event `after` (for the live view).",
        annotations=ro,
    )
    def proposal_progress(run_id: str, after: int = -1) -> CallToolResult:
        p = progress_payload(h, run_id, after)
        return _result(f"{run_id}: {p['run']['status']}", p)

    @apps.tool(
        resource_uri=VIEW_URI, visibility=["app"], description="Dashboard data for one proposal.", annotations=ro
    )
    def proposal_data(run_id: str) -> CallToolResult:
        p = proposal_payload(h, run_id)
        return _result(proposal_text(p), p)

    @apps.tool(resource_uri=VIEW_URI, visibility=["app"], description="Home view data.", annotations=ro)
    def studio_data() -> CallToolResult:
        p = home_payload(h)
        return _result("Mandate studio", p)

    apps.add_html_resource(
        VIEW_URI,
        VIEW_FILE.read_text(encoding="utf-8"),
        name="Mandate",
        description="Interactive proposal views: studio home, brief check, live progress and the proposal dashboard.",
        csp=ResourceCsp(),  # self-contained: no network, no CDN
        prefers_border=False,
    )
    return MCPServer("horizon-proposal-studio", title="Mandate studio", instructions=INSTRUCTIONS,
                     version="1.0.0", extensions=[apps])  # fmt: skip


def _latest(h: Horizon) -> str:
    for r in h.get("/api/runs"):
        if r["status"] in ("succeeded", "awaiting_approval") and (r.get("summary") or {}).get("headline"):
            return r["id"]
    raise RuntimeError("no finished proposal yet: generate one first")


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="horizon mcp", description="Mandate MCP server")
    ap.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    server = build_server()
    if not a.http:
        server.run("stdio")
        return 0
    import uvicorn

    uvicorn.run(server.streamable_http_app(host=a.host), host=a.host, port=a.port, log_level="info")
    return 0
