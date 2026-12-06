"""Revised requirements: client wording -> typed `RequirementDiff` -> (human confirms) -> new RFP version.

The diff is proposed by a model but never applied by one. A person (CLI prompt or the web UI's confirm
step) approves it, and `rfp.apply_diff` applies it deterministically, so a revision can only change what
the diff names.
"""

from __future__ import annotations

from pathlib import Path

from .config import SETTINGS
from .llm import LLM, spotlight
from .rfp import load_rfp
from .state import RFP, RequirementDiff

SYSTEM = (
    "You convert a client's revised requirement into a precise, minimal change set against the current RFP. "
    "Use existing ids where they exist (K-xx for KPIs, C-xx for constraints, R-xx for requirements). For "
    "budget changes edit params.cap_usd_m of the budget_cap constraint; for time to value edit params.months. "
    "Put anything that conflicts with the statement of work or hard constraints into out_of_scope. Do not "
    "change anything not asked for."
)


def baseline_rfp(run_dir: Path | None) -> RFP:
    """The RFP a revision applies to: the one used by the baseline run, else the shipped RFP."""
    if run_dir and (run_dir / "rfp.json").exists():
        return RFP.model_validate_json((run_dir / "rfp.json").read_text())
    return load_rfp()


def propose_diff(rfp: RFP, text: str, llm: LLM | None = None) -> RequirementDiff:
    llm = llm or LLM()
    return llm.structured(
        agent="intake",
        purpose="requirement_diff",
        spec=SETTINGS.profile.research,
        schema=RequirementDiff,
        system=SYSTEM,
        user=(
            f"CURRENT RFP:\n{spotlight('RFP', rfp.model_dump_json(indent=1))}\n\n"
            f"REVISED REQUIREMENT FROM CLIENT:\n{spotlight('REVISION', text)}"
        ),
    )
