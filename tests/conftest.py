"""Shared offline fixtures: the real RFP, evidence pack, business case and facts, plus a gate-clean deck."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Fixtures and fake answers were written against the original brief; GCC tests load the GCC brief explicitly.
os.environ.setdefault("HORIZON_RFP", "horizon")

sys.path.insert(0, str(Path(__file__).parent))

from fake_llm import GOOD_CONTENT, GOOD_PLANS, FakeLLM
from horizon_rfp_agents.business_case import BusinessCase
from horizon_rfp_agents.evidence import EvidencePack
from horizon_rfp_agents.facts import build_facts
from horizon_rfp_agents.realism import assess
from horizon_rfp_agents.rfp import load_rfp
from horizon_rfp_agents.state import Block, GhostDeck, Slide, SlideContent, SlidePlan


class Ctx:
    def __init__(self):
        self.rfp = load_rfp()
        self.ev = EvidencePack()
        self.kpis = assess(self.rfp)
        self.engine = BusinessCase(self.rfp)
        self.bc = self.engine.run()
        self.facts = build_facts(self.rfp, self.ev, self.bc, self.kpis)


@pytest.fixture(scope="session")
def world() -> Ctx:
    return Ctx()


def good_slides() -> list[Slide]:
    out = []
    for p in GOOD_PLANS:
        c = GOOD_CONTENT[p["id"]]
        plan = SlidePlan(**p)
        content = SlideContent(
            title=p["title"],
            left=Block(**c["left"]) if c.get("left") else None,
            right=Block(**c["right"]),
            takeaway=c["takeaway"],
            evidence_ids=c.get("evidence_ids", p.get("evidence_ids", [])),
            assumption_flags=c.get("assumption_flags", []),
            speaker_notes="The partner walks the client through this slide.",
        )
        out.append(Slide(id=p["id"], plan=plan, content=content))
    return out


def good_ghost(gt: str = "Fund a {{bc.g0_y1}} stage-gated pilot now: the base case pays back on cash.") -> GhostDeck:
    return GhostDeck(governing_thought=gt, slides=[SlidePlan(**p) for p in GOOD_PLANS])


@pytest.fixture
def slides() -> list[Slide]:
    return good_slides()


@pytest.fixture
def fake(world) -> FakeLLM:
    return FakeLLM(world.ev)
