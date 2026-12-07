"""Calibration fixes found on the first live GCC run (Entry 11 of the design journal)."""

from __future__ import annotations

import pytest

from conftest import good_slides
from horizon_rfp_agents.gates import g5_scope
from horizon_rfp_agents.rfp import load_rfp


@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("We reject ERP replacement and early suite purchase; fix the record first", True),
        ("Replacing the ERP is out of scope; we integrate with it", True),
        ("ERP replacement is not needed to hit the six-month benefits", True),
        ("We defer any POS migration until the pilot proves value", True),
        ("We will replace the ERP in phase two", False),
        ("Migrate to a new POS by the third quarter", False),
    ],
)
def test_scope_gate_reads_rejections_as_compliance(title, ok):
    s = good_slides()
    s[0] = s[0].model_copy(update={"content": s[0].content.model_copy(update={"title": title})})
    assert g5_scope(load_rfp(), s).passed is ok


@pytest.mark.parametrize(
    "text",
    [
        "Only revenue reaches your target; margin, forecast accuracy and availability do not",
        "Not achievable: gross margin 25.6-27.5%, forecast accuracy 67-72% and on-shelf availability 92-94%.",
        "These are stretches, not step changes: waste $9.8M-$12.0M, lost sales $16.5M-$21.0M.",
        "Your targets are not equally attainable: margin, accuracy and availability are out of reach",
        "We ask for $2.27M now; $2.07M unlocks only in tranches after the readout, starting at $0.78M.",
        "The ask is unchanged: we will commit $2.27M in year one and release $2.07M only after the pilot readout.",
    ],
)
def test_wording_check_skips_verdicts_and_the_ask(text):
    from horizon_rfp_agents.quality.claim_strength import exempt

    assert exempt(text)


@pytest.mark.parametrize(
    "text",
    [
        "We will cut waste by $4.0M in year one.",
        "The pilot delivers a 3-point gain in on-shelf availability.",
        "Funding the pilot will lift gross margin by 80 bps.",
    ],
)
def test_wording_check_still_checks_outcome_promises(text):
    from horizon_rfp_agents.quality.claim_strength import exempt

    assert exempt(text) is None


def test_conditional_wording_counts_as_hedged():
    from horizon_rfp_agents.quality.claim_strength import H, classify

    assert classify("Raising order quantities would inflate inventory and spoilage").level == H


def test_signoff_findings_that_only_echo_code_checks_are_dropped():
    from horizon_rfp_agents.agents.qa import drop_gate_echoes
    from horizon_rfp_agents.state import Checklist, ChecklistItem, CritiqueIssue

    cl = Checklist(
        persona="ceo",
        reasoning="",
        items=[ChecklistItem(id="C8", passed=False), ChecklistItem(id="C2", passed=False)],
        issues=[
            CritiqueIssue(
                slide_id="S08",
                severity="blocker",
                check="C8",
                problem="Deterministic gate G5 failed: scope breach detected.",
                fix="Remove it",
                owner="strategy",
            ),
            CritiqueIssue(
                slide_id="S03",
                severity="major",
                check="C2",
                problem="The diagnosis never says which root cause matters most.",
                fix="Rank them",
                owner="strategy",
            ),
        ],
        verdict="REVISE",
    )
    out = drop_gate_echoes(cl)
    assert [i.check for i in out.issues] == ["C2"]
    assert {i.id: i.passed for i in out.items} == {"C8": True, "C2": False}
    assert out.verdict == "REVISE"

    only_echo = cl.model_copy(update={"issues": cl.issues[:1], "items": [ChecklistItem(id="C8", passed=False)]})
    assert drop_gate_echoes(only_echo).verdict == "PASS"


def test_judges_see_rendered_assumption_flags(world):
    import json

    from conftest import good_slides
    from horizon_rfp_agents.agents.qa import deck_json

    s = good_slides()
    key = next(iter(world.facts))
    s[1] = s[1].model_copy(
        update={"content": s[1].content.model_copy(update={"assumption_flags": [f"Rate {{{{{key}}}}}"]})}
    )
    payload = json.loads(deck_json(s, world.facts))
    assert all("{{" not in f for sl in payload for f in sl["assumption_flags"])
