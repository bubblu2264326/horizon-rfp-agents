"""LangGraph orchestration: a fixed, code-controlled graph (not free-form agent chat).

intake -> research -> storyboard <-> skeleton_review -> write_slides -> qa --(clean, plateau or cap)--> finalize
                                                            ^                |
                                                            +-- revise <-----+ (strategy-owned issues)
                                                            +-- research_address <- (research-owned issues)

storyboard: best-of-N candidate storylines (SETTINGS.ghost_candidates), scored title-only by the critic panel,
  ties broken by a both-order pairwise comparison; the governing thought is computed from the verdicts.
skeleton_review: bull/bear debate on the chosen storyline, then the Partner (judge panel) approves or sends it
  back; on approval the lever set and governing thought are LOCKED for every later round and revision.
qa: code gates (incl. G13 claim strength, G15 sceptic), G8 support with the two-verifier removal rule, G11
  panel sign-off, G14 method critics. The loop stops when every gate passes, when the deck score has not
  improved for SETTINGS.plateau_patience rounds, or at SETTINGS.max_critique_rounds. Every round is logged;
  the best-scoring round ships and anything still open is disclosed, never looped forever.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from .agents.qa import QAAgent, as_gate, issues_from_gates
from .agents.research import ResearchAgent, extract_claims
from .agents.strategy import MANDATES, StrategyAgent
from .agents.strategy import digest as make_digest
from .business_case import BusinessCase
from .config import SETTINGS
from .events import EventBus
from .evidence import EvidencePack
from .facts import build_facts, render_text
from .gates import g0_rfp, run_code_gates
from .llm import LLM
from .quality import critics as qcritics
from .quality.stability_inputs import choose_levers, headline_ok, headline_template, lever_block, load_locks
from .quality.support import remove_killed
from .realism import assess
from .state import RFP, Claim, CritiqueIssue, GateResult, Locks, Slide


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
    # quality layer (additive)
    lever_set: list  # proposed LockedLever list (deterministic), frozen into `locks` on storyline approval
    locks: Locks | None
    headline: dict[str, Any]  # {"template", "text", "polished", "reason"}
    ghost_candidates: list[dict[str, Any]]
    debates: list[dict[str, Any]]
    score_history: list[list[int]]
    stop_reason: str
    panel_votes: list[dict[str, Any]]
    support_log: list[dict[str, Any]]
    method_critics: list[dict[str, Any]]


def deck_score(gates: list[GateResult], issues: list[CritiqueIssue]) -> tuple[int, int, int, int]:
    """Lower is better: blocking gate failures, then serious issues, then failed gates, then all findings."""
    blocking = sum(1 for g in gates if g.blocking and not g.passed)
    serious = sum(1 for i in issues if i.severity in ("blocker", "major"))
    findings = sum(len(g.issues) for g in gates if not g.passed)
    return blocking, serious, sum(1 for g in gates if not g.passed), findings


def plateaued(history: list[list[int]] | list[tuple], patience: int) -> bool:
    """True when the best score has not improved for `patience` consecutive rounds."""
    if patience <= 0 or len(history) <= patience:
        return False
    best_round = min(range(len(history)), key=lambda i: (tuple(history[i]), i))
    return len(history) - 1 - best_round >= patience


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
    def __init__(
        self,
        llm: LLM | None = None,
        ev: EvidencePack | None = None,
        bus: EventBus | None = None,
        baseline_dir: Path | None = None,
    ):
        self.baseline_locks = load_locks(baseline_dir)
        self.baseline_name = baseline_dir.name if baseline_dir else None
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
            "locks": None,
            "ghost_candidates": [],
            "debates": [],
            "score_history": [],
            "stop_reason": "",
            "panel_votes": [],
            "support_log": [],
            "method_critics": [],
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
        bl = self.baseline_locks
        if bl and bl.levers:
            levers, src = bl.levers, f"locked in baseline run {self.baseline_name}"
        else:
            levers, src = choose_levers(res, st["bc"]), "chosen by rule: business-case value, then time to value"
        self._log(
            st,
            "research",
            f"lever set ({src}): " + ", ".join(f"{lv.name} [{lv.category}]" for lv in levers),
            levers=[lv.model_dump() for lv in levers],
        )
        dig = make_digest(res, [c for c in claims if c.verified or c.kind != "evidence"], st["kpis"])
        return {"research": res, "claims": claims, "digest": dig + lever_block(levers, src), "lever_set": levers}

    @staticmethod
    def _display(st: S):
        """Fill fact placeholders for text that leaves the pipeline as an event (people read it live)."""
        facts = st["facts"]
        return lambda text: render_text(text or "", facts)[0]

    def _headline(self, st: S) -> dict[str, Any]:
        """Governing thought from computed verdicts; reused from the baseline when the verdicts are unchanged."""
        verdicts = {k.kpi_id: k.verdict for k in st["kpis"]}
        bl = self.baseline_locks
        if bl and bl.governing_thought and bl.verdicts == verdicts:
            return {
                "template": bl.headline_template,
                "text": bl.governing_thought,
                "polished": False,
                "reason": f"reused from baseline {self.baseline_name} (verdicts unchanged)",
            }
        template, must = headline_template(st["kpis"], st["facts"])
        out = {"template": template, "text": template, "polished": False, "reason": "template"}
        if SETTINGS.headline_polish:
            try:
                cand = self.strategy.polish_headline(template, must)
            except Exception as e:  # polish is optional; the template is always valid
                out["reason"] = f"polish failed ({type(e).__name__}); template kept"
                return out
            ok, why = headline_ok(cand, template, must)
            out.update(
                {"text": cand, "polished": True, "reason": "polish kept every key fact"}
                if ok
                else {"reason": f"polish rejected: {why}; template kept", "rejected": cand}
            )
        return out

    def storyboard(self, st: S) -> S:
        fb = st["skeleton_reviews"][-1].issues if st.get("skeleton_reviews") else None
        r = self._display(st)
        head = st.get("headline") or self._headline(st)
        gt = head["text"]
        out: S = {"headline": head}
        if fb:  # Partner sent it back: revise the chosen storyline, keep the governing thought
            ghost = self.strategy.ghost_deck(
                st["rfp"], st["digest"], st["facts"], fb, st.get("ghost"), governing_thought=gt
            )
        else:
            n = max(1, SETTINGS.ghost_candidates)
            mandates = [MANDATES[i % len(MANDATES)] for i in range(n)]
            mandates = [(m if i < len(MANDATES) else (f"{m[0]}-{i}", m[1])) for i, m in enumerate(mandates)]
            with ThreadPoolExecutor(max_workers=min(n, SETTINGS.max_parallel)) as ex:
                ghosts = list(
                    ex.map(
                        lambda m: self.strategy.ghost_deck(
                            st["rfp"], st["digest"], st["facts"], mandate=m if n > 1 else None, governing_thought=gt
                        ),
                        mandates,
                    )
                )
            for g in ghosts:
                g.governing_thought = gt
            cands = []
            if n > 1:
                for (tag, _), g in zip(mandates, ghosts, strict=True):
                    sc = self.qa.score_ghost(st["rfp"], g, st["facts"], st["kpis"], tag)
                    cands.append(
                        {"mandate": tag, "score": list(sc["score"]), "failed": sc["failed"], "slides": len(g.slides)}
                    )
                order = sorted(range(n), key=lambda i: (tuple(cands[i]["score"]), i))
                pick, tie = order[0], None
                if (
                    SETTINGS.pairwise_tiebreak
                    and len(order) > 1
                    and cands[order[0]]["score"] == cands[order[1]]["score"]
                ):
                    a, b = order[0], order[1]
                    res = self.qa.pairwise_ghosts(
                        ghosts[a], ghosts[b], st["facts"], f"{mandates[a][0]}~{mandates[b][0]}"
                    )
                    tie = {
                        "between": [mandates[a][0], mandates[b][0]],
                        "winner": res.winner,
                        "consistent": res.consistent,
                        "inconsistent": res.inconsistent,
                        "votes": res.votes,
                    }
                    pick = b if res.winner == "B" else a
                for i, c in enumerate(cands):
                    c["chosen"] = i == pick
                ghost = ghosts[pick]
                self._log(
                    st,
                    "storyboard",
                    f"{n} candidate storylines scored by the critic panel; chose '{mandates[pick][0]}' "
                    f"(score {cands[pick]['score']})" + (f"; pairwise tie-break: {tie['winner']}" if tie else ""),
                    candidates=cands,
                    tiebreak=tie,
                )
                out["ghost_candidates"] = cands + ([{"tiebreak": tie}] if tie else [])
            else:
                ghost = ghosts[0]
        ghost.governing_thought = gt
        self._log(
            st,
            "storyboard",
            f"Outline of {len(ghost.slides)} slides. The answer: {r(ghost.governing_thought)[:110]}",
            governing_thought=r(ghost.governing_thought),
            headline=head,
            slides=[{"id": p.id, "title": r(p.title), "layout": p.layout, "chart": p.chart} for p in ghost.slides],
        )
        out["ghost"] = ghost
        return out

    def skeleton_review(self, st: S) -> S:
        rnd = st["skeleton_rounds"] + 1
        debate = self.qa.debate(
            st["rfp"], st["ghost"], st["kpis"], st["digest"], st["facts"], SETTINGS.debate_rounds, f"s{rnd}"
        )
        cl = self.qa.review_skeleton(st["rfp"], st["ghost"], st["kpis"], st["facts"], debate, f":s{rnd}")
        major = [i for i in cl.issues if i.severity in ("blocker", "major")]
        out: S = {
            "skeleton_reviews": st["skeleton_reviews"] + [cl],
            "skeleton_rounds": rnd,
            "debates": [*st.get("debates", []), {"round": rnd, "arguments": [a.model_dump() for a in debate]}],
        }
        approved = not major or rnd >= SETTINGS.max_skeleton_rounds
        if approved:  # freeze the decisions that passed review: later rounds and revisions reuse them
            out["locks"] = Locks(
                levers=st.get("lever_set", []),
                headline_template=st.get("headline", {}).get("template", ""),
                governing_thought=st["ghost"].governing_thought,
                verdicts={k.kpi_id: k.verdict for k in st["kpis"]},
                source=f"baseline {self.baseline_name}" if self.baseline_locks else "this run",
            )
        self._log(
            st,
            "skeleton_review",
            (
                "Partner approved the storyline"
                if cl.verdict == "PASS"
                else f"Partner sent the storyline back with {len(cl.issues)} point(s) to fix"
            )
            + (f" after a {len(debate)}-turn bull/bear debate" if debate else "")
            + ("; lever set and governing thought locked" if approved else ""),
            verdict=cl.verdict,
            issues=[i.model_dump() for i in cl.issues],
            debate=[{"stance": a.stance, "summary": a.summary, "points": len(a.points)} for a in debate],
        )
        return out

    def route_skeleton(self, st: S) -> str:
        last = st["skeleton_reviews"][-1]
        major = [i for i in last.issues if i.severity in ("blocker", "major")]
        return "storyboard" if major and st["skeleton_rounds"] < SETTINGS.max_skeleton_rounds else "write_slides"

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
        slides = st["slides"]
        # G8 support first: a claim two independent verifiers reject is deleted before anything else looks.
        sup = self.qa.entailment(slides, st["facts"], rnd, st["claims"])
        removed = []
        if sup.killed:
            slides, actions = remove_killed(slides, sup.killed)
            done = {(a["slide_id"], a["where"]) for a in actions if a["action"] == "removed"}
            for i in sup.gate.issues:
                if (i["slide_id"], i["where"]) in done:
                    i["action"] = "removed"
            removed = actions
        levels = self.qa.certainty_levels(slides, st["facts"], rnd) if SETTINGS.claim_strength_llm else None
        gates = run_code_gates(
            st["rfp"], st["bc_engine"], st["bc"], st["claims"], slides, st["facts"], st["kpis"], self.ev, levels
        )
        gates.append(sup.gate)
        gt = st["ghost"].governing_thought
        partner, ceo, votes = self.qa.critics(st["rfp"], slides, st["facts"], gates, rnd, st["kpis"])
        gates += [as_gate(partner, rnd), as_gate(ceo, rnd)]
        mres = self.qa.method_critics(st["rfp"], slides, st["facts"], st["kpis"], gt, rnd)
        gates += [qcritics.as_gate(m, rnd) for m in mres]
        issues = issues_from_gates(gates)
        for cl in (partner, ceo):
            issues += [i for i in cl.issues if i.severity in ("blocker", "major")]
        failed = [g.gate for g in gates if not g.passed]
        score = deck_score(gates, issues)
        history = [*st.get("score_history", []), list(score)]
        best = st.get("best")
        if best is None or score < best["score"]:
            best = {"round": rnd, "score": score, "slides": slides, "pending": issues}
        blocking_fail = [g for g in gates if g.blocking and not g.passed]
        if not blocking_fail and not issues:
            stop = "clean"
        elif rnd >= SETTINGS.max_critique_rounds:
            stop = "cap"
        elif plateaued(history, SETTINGS.plateau_patience):
            stop = "plateau"
        else:
            stop = ""
        self._log(
            st,
            "qa",
            f"round {rnd}: {sum(g.passed for g in gates)}/{len(gates)} gates passed; failed "
            f"{failed or 'none'}; {len(issues)} issues routed; score {list(score)}"
            + (
                f"; {sum(1 for a in removed if a['action'] == 'removed')} unsupported claim(s) removed"
                if removed
                else ""
            )
            + (f"; stopping ({stop})" if stop else ""),
            round=rnd,
            score=list(score),
            best_round=best["round"],
            stop_reason=stop or None,
            gates=[
                {"gate": g.gate, "name": g.name, "passed": g.passed, "blocking": g.blocking, "details": g.details}
                for g in gates
            ],
            issues=[i.model_dump() for i in issues],
        )
        return {
            "round": rnd,
            "slides": slides,
            "gates_history": st["gates_history"] + [gates],
            "critiques": st["critiques"] + [{"round": rnd, "partner": partner, "ceo": ceo, "panel": votes}],
            "pending": issues,
            "best": best,
            "score_history": history,
            "stop_reason": stop,
            "support_log": [
                *st.get("support_log", []),
                {"round": rnd, "votes": sup.votes, "removed": removed, "details": sup.gate.details},
            ],
            "method_critics": st.get("method_critics", [])
            + [
                {
                    "round": rnd,
                    "critic": m.critic.id,
                    "failed": m.failed_items,
                    "llm": m.llm.model_dump() if m.llm else None,
                }
                for m in mres
            ],
        }

    def route_qa(self, st: S) -> str:
        if st.get("stop_reason"):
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
            locks = st.get("locks")
            gt = locks.governing_thought if locks and locks.governing_thought else ghost.governing_thought
            ghost = self.strategy.ghost_deck(
                st["rfp"], st["digest"], st["facts"], deck_level, ghost, governing_thought=gt
            )
            ghost.governing_thought = gt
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
        note += f"; stopped: {st.get('stop_reason') or 'cap'}"
        self._log(
            st,
            "finalize",
            f"done after {st['round']} QA round(s); {len(pending)} issues disclosed as open{note}",
            kept_round=kept,
            unresolved=[i.model_dump() for i in pending],
            score_history=st.get("score_history", []),
            stop_reason=st.get("stop_reason"),
        )
        if not st.get("locks"):
            out["locks"] = Locks(
                levers=st.get("lever_set", []),
                governing_thought=st["ghost"].governing_thought,
                verdicts={k.kpi_id: k.verdict for k in st["kpis"]},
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
        limit = 20 + 4 * (SETTINGS.max_critique_rounds + SETTINGS.max_skeleton_rounds)
        return app.invoke({"rfp": rfp}, {"recursion_limit": limit})
