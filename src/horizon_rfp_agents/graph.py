"""LangGraph orchestration: a fixed, code-controlled graph (not free-form agent chat).

intake -> research -> storyboard <-> skeleton_review -> write_slides -> qa --(pass or cap)--> finalize
                                                            ^                |
                                                            +-- revise <-----+ (strategy-owned issues)
                                                            +-- research_address <- (research-owned issues)

Loop limits: skeleton review 1 revision; critique loop SETTINGS.max_critique_rounds rounds. Anything still
unresolved is disclosed (risks slide notes + trace), never looped forever.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from .agents.qa import QAAgent, as_gate, issues_from_gates
from .agents.research import ResearchAgent, extract_claims
from .agents.strategy import StrategyAgent
from .agents.strategy import digest as make_digest
from .business_case import BusinessCase
from .config import SETTINGS
from .events import EventBus
from .evidence import EvidencePack
from .facts import build_facts, render_text
from .gates import g0_rfp, run_code_gates
from .llm import LLM
from .realism import assess
from .state import RFP, Claim, CritiqueIssue, GateResult, Slide


class S(TypedDict, total=False):
    rfp: RFP
    log: list[dict[str, Any]]
    kpis: list
    bc_engine: Any
    bc: dict
    facts: dict
    research: dict
    claims: list[Claim]
    digest: str
    ghost: Any
    skeleton_rounds: int
    skeleton_reviews: list
    slides: list[Slide]
    round: int
    gates_history: list[list[GateResult]]
    critiques: list
    pending: list[CritiqueIssue]
    unresolved: list[CritiqueIssue]
    addenda: list
    best: dict[str, Any]  # best-scoring deck so far: {"round", "score", "slides", "pending"}
    kept_round: int


def deck_score(gates: list[GateResult], issues: list[CritiqueIssue]) -> tuple[int, int, int]:
    """Lower is better: blocking gate failures first, then serious critique issues, then any failure."""
    blocking = sum(1 for g in gates if g.blocking and not g.passed)
    serious = sum(1 for i in issues if i.severity in ("blocker", "major"))
    return blocking, serious, sum(1 for g in gates if not g.passed)


# Which agent owns each node (drives the UI's swim-lanes and the cost split).
NODE_AGENT = {
    "intake": "system",
    "research": "research",
    "storyboard": "strategy",
    "skeleton_review": "qa",
    "write_slides": "strategy",
    "qa": "qa",
    "research_address": "research",
    "revise": "strategy",
    "finalize": "system",
}


# Topology as data: `build()` compiles it and the API serves it to the UI, so the drawing can't drift.
NODES = [
    "intake",
    "research",
    "storyboard",
    "skeleton_review",
    "write_slides",
    "qa",
    "research_address",
    "revise",
    "finalize",
]
NODE_FN = {"research": "research_node", "qa": "qa_node"}
EDGES = [
    ("intake", "research"),
    ("research", "storyboard"),
    ("storyboard", "skeleton_review"),
    ("write_slides", "qa"),
    ("research_address", "revise"),
    ("revise", "qa"),
]
BRANCHES = {
    "skeleton_review": ("route_skeleton", ["storyboard", "write_slides"]),
    "qa": ("route_qa", ["finalize", "revise", "research_address"]),
}


class Pipeline:
    def __init__(self, llm: LLM | None = None, ev: EvidencePack | None = None, bus: EventBus | None = None):
        self.llm = llm or LLM()
        self.ev = ev or EvidencePack()
        self.bus = bus or EventBus()
        self.llm.ledger.listener = self._on_llm_call
        self.research = ResearchAgent(self.llm, self.ev)
        self.strategy = StrategyAgent(self.llm)
        self.qa = QAAgent(self.llm, self.ev)

    @property
    def events(self) -> list[dict[str, Any]]:
        return self.bus.events

    def _log(self, st: S, node: str, msg: str, **data: Any) -> None:
        self.bus.emit("log", node, msg, **data)

    def _on_llm_call(self, rec) -> None:
        self.bus.emit(
            "llm_call",
            rec.agent,
            None,
            purpose=rec.purpose,
            provider=rec.provider,
            model=rec.model,
            input_tokens=rec.input_tokens,
            output_tokens=rec.output_tokens,
            usd=round(rec.usd, 6),
            list_usd=round(rec.list_usd, 6),
            latency_s=round(rec.latency_s, 2),
            cache_hit=rec.cache_hit,
            repairs=rec.repairs,
            fallback=rec.fallback_used,
            ok=rec.ok,
            saved_usd=round(rec.saved_usd, 6),
            run_usd=round(self.llm.ledger.usd, 6),
        )

    def _node(self, name: str, fn: Callable[[S], S]) -> Callable[[S], S]:
        """Wrap a node so every execution is bracketed by start/end events with timing."""

        @functools.wraps(fn)
        def run(st: S) -> S:
            t0 = time.perf_counter()
            self.bus.emit("node_start", name, None, agent=NODE_AGENT[name], round=st.get("round", 0))
            try:
                out = fn(st)
            except Exception as e:
                self.bus.emit("node_error", name, f"{type(e).__name__}: {e}", agent=NODE_AGENT[name])
                raise
            self.bus.emit("node_end", name, None, agent=NODE_AGENT[name], duration_s=round(time.perf_counter() - t0, 2))
            return out

        return run

    # ------------------------------------------------------------------ nodes
    def intake(self, st: S) -> S:
        rfp = st["rfp"]
        g0 = g0_rfp(rfp)
        kpis = assess(rfp)
        eng = BusinessCase(rfp)
        bc = eng.run()
        facts = build_facts(rfp, self.ev, bc, kpis)
        self._log(
            st,
            "intake",
            f"{g0.details}; {len(self.ev.items)} evidence items; base case cost "
            f"${bc['scenarios']['base']['cost_total']:.2f}M; {len(facts)} facts registered",
        )
        return {
            "kpis": kpis,
            "bc_engine": eng,
            "bc": bc,
            "facts": facts,
            "round": 0,
            "skeleton_rounds": 0,
            "gates_history": [],
            "critiques": [],
            "unresolved": [],
            "addenda": [],
            "skeleton_reviews": [],
        }

    def research_node(self, st: S) -> S:
        res = self.research.run(st["rfp"], st["kpis"], st["bc"]["assumptions"])
        claims = extract_claims(res, self.ev)
        rat = {r.kpi_id: r for r in res["kpi_rationales"].items}
        for k in st["kpis"]:
            if k.kpi_id in rat:
                k.rationale, k.measurement_note = rat[k.kpi_id].rationale, rat[k.kpi_id].measurement_note
        ver = sum(c.verified for c in claims if c.kind == "evidence")
        tot = sum(1 for c in claims if c.kind == "evidence")
        self._log(
            st,
            "research",
            f"{len(res['issue_tree'].root_causes)} root causes, "
            f"{sum(len(w.levers) for w in res['workstreams'])} levers, {ver}/{tot} evidenced claims verified "
            f"(unverified dropped)",
            root_causes=[r.model_dump() for r in res["issue_tree"].root_causes],
            workstreams=[
                {
                    "pillar": w.pillar,
                    "summary": w.summary,
                    "levers": [{"id": lev.id, "name": lev.name, "ttv": lev.time_to_value} for lev in w.levers],
                }
                for w in res["workstreams"]
            ],
            claims_verified=ver,
            claims_total=tot,
        )
        return {
            "research": res,
            "claims": claims,
            "digest": make_digest(res, [c for c in claims if c.verified or c.kind != "evidence"], st["kpis"]),
        }

    @staticmethod
    def _display(st: S):
        """Fill fact placeholders for text that leaves the pipeline as an event (people read it live)."""
        facts = st["facts"]
        return lambda text: render_text(text or "", facts)[0]

    def storyboard(self, st: S) -> S:
        fb = st["skeleton_reviews"][-1].issues if st.get("skeleton_reviews") else None
        ghost = self.strategy.ghost_deck(st["rfp"], st["digest"], st["facts"], fb, st.get("ghost"))
        r = self._display(st)
        self._log(
            st,
            "storyboard",
            f"Outline of {len(ghost.slides)} slides. The answer: {r(ghost.governing_thought)[:110]}",
            governing_thought=r(ghost.governing_thought),
            slides=[{"id": p.id, "title": r(p.title), "layout": p.layout, "chart": p.chart} for p in ghost.slides],
        )
        return {"ghost": ghost}

    def skeleton_review(self, st: S) -> S:
        cl = self.qa.review_skeleton(st["rfp"], st["ghost"], st["kpis"])
        self._log(
            st,
            "skeleton_review",
            (
                "Partner approved the storyline"
                if cl.verdict == "PASS"
                else f"Partner sent the storyline back with {len(cl.issues)} point(s) to fix"
            ),
            verdict=cl.verdict,
            issues=[i.model_dump() for i in cl.issues],
        )
        return {"skeleton_reviews": st["skeleton_reviews"] + [cl], "skeleton_rounds": st["skeleton_rounds"] + 1}

    def route_skeleton(self, st: S) -> str:
        last = st["skeleton_reviews"][-1]
        major = [i for i in last.issues if i.severity in ("blocker", "major")]
        return "storyboard" if major and st["skeleton_rounds"] < 2 else "write_slides"

    def write_slides(self, st: S) -> S:
        contents = self.strategy.write_all(st["rfp"], st["ghost"], st["digest"], st["facts"])
        slides = [Slide(id=p.id, plan=p, content=contents[p.id]) for p in st["ghost"].slides]
        r = self._display(st)
        self._log(
            st,
            "write_slides",
            f"{len(slides)} slides written",
            slides=[{"id": s.id, "title": r(s.content.title), "takeaway": r(s.content.takeaway)} for s in slides],
        )
        return {"slides": slides}

    def qa_node(self, st: S) -> S:
        rnd = st["round"] + 1
        gates = run_code_gates(
            st["rfp"], st["bc_engine"], st["bc"], st["claims"], st["slides"], st["facts"], st["kpis"], self.ev
        )
        gates.append(self.qa.entailment(st["slides"], st["facts"], rnd))
        partner, ceo = self.qa.critics(st["rfp"], st["slides"], st["facts"], gates, rnd)
        gates += [as_gate(partner, rnd), as_gate(ceo, rnd)]
        issues = issues_from_gates(gates)
        for cl in (partner, ceo):
            issues += [i for i in cl.issues if i.severity in ("blocker", "major")]
        failed = [g.gate for g in gates if not g.passed]
        self._log(
            st,
            "qa",
            f"round {rnd}: {sum(g.passed for g in gates)}/{len(gates)} gates passed; failed "
            f"{failed or 'none'}; {len(issues)} issues routed",
            round=rnd,
            gates=[
                {"gate": g.gate, "name": g.name, "passed": g.passed, "blocking": g.blocking, "details": g.details}
                for g in gates
            ],
            issues=[i.model_dump() for i in issues],
        )
        score = deck_score(gates, issues)
        best = st.get("best")
        if best is None or score < best["score"]:
            best = {"round": rnd, "score": score, "slides": st["slides"], "pending": issues}
        return {
            "round": rnd,
            "gates_history": st["gates_history"] + [gates],
            "critiques": st["critiques"] + [{"round": rnd, "partner": partner, "ceo": ceo}],
            "pending": issues,
            "best": best,
        }

    def route_qa(self, st: S) -> str:
        gates = st["gates_history"][-1]
        blocking_fail = [g for g in gates if g.blocking and not g.passed]
        if not blocking_fail and not st["pending"]:
            return "finalize"
        if st["round"] >= SETTINGS.max_critique_rounds:
            return "finalize"
        if any(i.owner == "research" for i in st["pending"]):
            return "research_address"
        return "revise"

    def research_address(self, st: S) -> S:
        mine = [i for i in st["pending"] if i.owner == "research"]
        add = self.research.address(st["rfp"], mine)
        new_claims = []
        for it in add.items:
            for pt in it.support:
                ok, why = self.ev.verify_quote(pt.evidence_id, pt.quote) if pt.kind == "evidence" else (False, "")
                new_claims.append(
                    Claim(
                        id=f"CL-A{len(st['claims']) + len(new_claims) + 1:03d}",
                        text=pt.statement,
                        evidence_id=pt.evidence_id,
                        quote=pt.quote,
                        kind=pt.kind,
                        origin=f"addendum:{it.slide_id}",
                        verified=ok,
                        problem=None if ok else why,
                    )
                )
        extra = "\n".join(
            f"- [{it.slide_id}] {it.response}" + (f" DATA GAP: {it.new_data_gap}" if it.new_data_gap else "")
            for it in add.items
        )
        vc = "\n".join(f"- {c.id} [{c.evidence_id}] {c.text}" for c in new_claims if c.verified)
        self._log(
            st,
            "research_address",
            f"answered {len(add.items)} research issues; "
            f"{sum(c.verified for c in new_claims)}/{len(new_claims)} new claims verified",
        )
        pending = [
            CritiqueIssue(
                slide_id=i.slide_id,
                severity=i.severity,
                check=i.check,
                problem=i.problem,
                fix=i.fix + " (Research has now responded - use the RESEARCH ADDENDUM.)",
                owner="strategy",
            )
            if i.owner == "research"
            else i
            for i in st["pending"]
        ]
        return {
            "claims": st["claims"] + new_claims,
            "addenda": st["addenda"] + [add],
            "pending": pending,
            "digest": st["digest"]
            + f"\n\nRESEARCH ADDENDUM (round {st['round']}):\n{extra}\nNEW VERIFIED CLAIMS:\n{vc}",
        }

    def revise(self, st: S) -> S:
        pending = st["pending"]
        deck_level = [
            i for i in pending if i.slide_id in ("DECK", "") or i.slide_id not in {s.id for s in st["slides"]}
        ]
        ghost = st["ghost"]
        slides = {s.id: s for s in st["slides"]}
        if deck_level:
            ghost = self.strategy.ghost_deck(st["rfp"], st["digest"], st["facts"], deck_level, ghost)
            old_plans = {s.id: s.plan.model_dump_json() for s in st["slides"]}
            new_ids = [p.id for p in ghost.slides]
            todo = {p.id: (None, None) for p in ghost.slides if old_plans.get(p.id) != p.model_dump_json()}
        else:
            new_ids = [s.id for s in st["slides"]]
            todo = {}
        by_slide: dict[str, list[str]] = {}
        for i in pending:
            if i.slide_id in new_ids:
                by_slide.setdefault(i.slide_id, []).append(f"[{i.severity}/{i.check}] {i.problem} -> {i.fix}")
        for sid, iss in by_slide.items():
            prev = slides[sid].content if sid in slides else None
            todo[sid] = (iss, prev)
        contents = self.strategy.write_all(st["rfp"], ghost, st["digest"], st["facts"], todo)
        plans = {p.id: p for p in ghost.slides}
        out = []
        for sid in new_ids:
            if sid in contents:
                rev = (slides[sid].revision + 1) if sid in slides else 0
                out.append(Slide(id=sid, plan=plans[sid], content=contents[sid], revision=rev))
            else:
                out.append(slides[sid].model_copy(update={"plan": plans[sid]}))
        self._log(
            st,
            "revise",
            f"rewrote {len(contents)} slides ({', '.join(sorted(contents))}); deck-level replans: {len(deck_level)}",
            rewritten=sorted(contents),
        )
        return {"slides": out, "ghost": ghost}

    def finalize(self, st: S) -> S:
        # Regression guard: a revision can fix the critics' points and break something else. If the last
        # round scores worse than an earlier one, ship the better deck and disclose that round's issues.
        best, kept = st["best"], st["round"]
        out: S = {}
        if best["round"] != st["round"]:
            kept = best["round"]
            out["slides"] = best["slides"]
        pending = best["pending"] if kept != st["round"] else st.get("pending", [])
        out["unresolved"] = list(pending)
        out["kept_round"] = kept
        note = f"; kept the round-{kept} deck (the final revision scored worse)" if kept != st["round"] else ""
        self._log(
            st,
            "finalize",
            f"done after {st['round']} QA round(s); {len(pending)} issues disclosed as open{note}",
            kept_round=kept,
            unresolved=[i.model_dump() for i in pending],
        )
        return out

    # ------------------------------------------------------------------ graph
    def build(self, checkpointer: Any = None):
        """Compile the graph. A LangGraph checkpointer (optional) makes runs resumable per thread_id."""
        g = StateGraph(S)
        for name in NODES:
            g.add_node(name, self._node(name, getattr(self, NODE_FN.get(name, name))))
        g.set_entry_point(NODES[0])
        for a, b in EDGES:
            g.add_edge(a, b)
        for src, (router, targets) in BRANCHES.items():
            g.add_conditional_edges(src, getattr(self, router), {t: t for t in targets})
        g.add_edge("finalize", END)
        return g.compile(checkpointer=checkpointer)

    def run(self, rfp: RFP) -> S:
        app = self.build()
        return app.invoke({"rfp": rfp}, {"recursion_limit": 40})
