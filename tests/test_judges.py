"""Judge reliability: binary items with pointers, panel aggregation, both-order pairwise, cross-family panels."""

from horizon_rfp_agents.config import (
    DEEPSEEK_FLASH,
    GEMINI_FLASH_LITE,
    GEMINI_HYDROGEN,
    PROFILES,
    cross_family,
)
from horizon_rfp_agents.quality.judges import Item, aggregate, pairwise, validate_pointer
from horizon_rfp_agents.state import Checklist, ChecklistItem, PairwiseVerdict

ITEMS = [Item("P1", "Governing thought is clear"), Item("P5", "No overpromising", severity="blocker")]
TEXT = {"S02": "Horizon should fund a pilot now", "S05": "We will hit every target next year"}


def cl(items, issues=(), verdict="REVISE"):
    return Checklist(persona="partner", reasoning="r", items=items, issues=list(issues), verdict=verdict)


def fail(iid, sid="S05", quote="hit every target"):
    return ChecklistItem(id=iid, passed=False, slide_ids=[sid], quote=quote)


def ok(iid):
    return ChecklistItem(id=iid, passed=True)


def test_pointer_rules():
    assert validate_pointer(fail("P5"), TEXT)
    assert not validate_pointer(fail("P5", quote="text that is not on the slide"), TEXT)
    assert not validate_pointer(fail("P5", sid="S99"), TEXT)
    assert validate_pointer(fail("P5", sid="DECK", quote=""), TEXT)  # deck-level absence
    assert not validate_pointer(ChecklistItem(id="P5", passed=False, slide_ids=["S05"], quote=""), TEXT)


def test_majority_across_panel():
    panel = [("a", cl([ok("P1"), fail("P5")])), ("b", cl([ok("P1"), fail("P5")])), ("c", cl([ok("P1"), ok("P5")]))]
    agg, detail = aggregate("partner", ITEMS, panel, TEXT)
    assert {i.id: i.passed for i in agg.items} == {"P1": True, "P5": False}
    assert detail["items"]["P5"] == {"pass": 1, "fail": 2, "unanchored": 0, "passed": False}
    assert agg.verdict == "REVISE"
    assert any(i.check == "P5" and i.severity == "blocker" for i in agg.issues)  # failed item reaches the writer


def test_chair_breaks_ties():
    agg, _ = aggregate("partner", ITEMS, [("chair", cl([ok("P1"), fail("P5")])), ("b", cl([ok("P1"), ok("P5")]))], TEXT)
    assert not next(i for i in agg.items if i.id == "P5").passed
    agg, _ = aggregate("partner", ITEMS, [("chair", cl([ok("P1"), ok("P5")])), ("b", cl([ok("P1"), fail("P5")]))], TEXT)
    assert next(i for i in agg.items if i.id == "P5").passed


def test_unanchored_fail_is_discarded_with_its_issue():
    from horizon_rfp_agents.state import CritiqueIssue

    iss = CritiqueIssue(slide_id="S05", severity="major", check="P5", problem="p", fix="f", owner="strategy")
    bad = cl([ok("P1"), fail("P5", quote="invented span")], [iss])
    agg, detail = aggregate("partner", ITEMS, [("solo", bad)], TEXT)
    assert all(i.passed for i in agg.items) and not agg.issues
    assert detail["items"]["P5"]["unanchored"] == 1


def test_issue_without_item_needs_majority():
    from horizon_rfp_agents.state import CritiqueIssue

    stray = CritiqueIssue(slide_id="S02", severity="major", check="tone", problem="p", fix="f", owner="strategy")
    panel = [
        ("a", cl([ok("P1"), ok("P5")], [stray], "PASS")),
        ("b", cl([ok("P1"), ok("P5")], [], "PASS")),
        ("c", cl([ok("P1"), ok("P5")], [], "PASS")),
    ]
    agg, _ = aggregate("partner", ITEMS, panel, TEXT)
    assert not agg.issues and agg.verdict == "PASS"
    panel[1] = ("b", cl([ok("P1"), ok("P5")], [stray], "PASS"))
    agg, _ = aggregate("partner", ITEMS, panel, TEXT)
    assert len(agg.issues) == 1 and agg.verdict == "REVISE"


def judge(answer_for_order):
    """answer_for_order(first_text, second_text) -> 'first' | 'second' | 'tie'."""

    def call(system, user):
        first = user.split("FIRST DRAFT:\n")[1].split("\n\nSECOND DRAFT:")[0]
        second = user.split("SECOND DRAFT:\n")[1]
        return PairwiseVerdict(reasoning="r", better=answer_for_order(first, second))

    return call


def test_pairwise_counts_only_order_consistent_verdicts():
    prefers_a = judge(lambda f, s: "first" if f == "A-text" else "second")
    position_biased = judge(lambda f, s: "first")
    out = pairwise([("good", prefers_a), ("biased", position_biased)], "A-text", "B-text", "rubric")
    assert out.winner == "A" and out.consistent == 1 and out.inconsistent == 1
    out = pairwise([("biased", position_biased)], "A-text", "B-text", "rubric")
    assert out.winner == "tie" and out.inconsistent == 1


def test_panel_prefers_other_family_and_degrades():
    assert cross_family((DEEPSEEK_FLASH, GEMINI_HYDROGEN), DEEPSEEK_FLASH) == (GEMINI_HYDROGEN,)
    assert cross_family((DEEPSEEK_FLASH,), DEEPSEEK_FLASH) == (DEEPSEEK_FLASH,)  # single-key profile still works
    assert PROFILES["budget"].panel == (GEMINI_HYDROGEN, GEMINI_FLASH_LITE)
    assert len(PROFILES["budget"].verifiers) == 2
    assert all(s.family != "deepseek" for s in PROFILES["budget"].panel)
