"""Runtime configuration: paths, model routing profiles, prices.

Model choice is configuration, not code: switching profile changes every
agent's model without touching the pipeline. Prices are USD per 1M tokens,
checked 6 Dec 2026 (see research/04-model-selection.md).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RUNS = ROOT / "runs"
CACHE_DIR = ROOT / ".cache"

load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class ModelSpec:
    provider: str  # "deepseek" | "gemini"
    model: str
    effort: str | None = None
    # USD per 1M tokens: input (cache miss), input (cache hit), output
    price_in: float = 0.0
    price_cached: float = 0.0
    price_out: float = 0.0
    list_price_note: str = ""

    @property
    def family(self) -> str:
        return self.provider


DEEPSEEK_FLASH = ModelSpec("deepseek", "deepseek-flash", "high", 0.30, 0.006, 1.20, "peak price; off-peak is half")
DEEPSEEK_FLASH_LOW = ModelSpec("deepseek", "deepseek-flash", "low", 0.30, 0.006, 1.20, "peak price; off-peak is half")
GEMINI_HYDROGEN = ModelSpec(
    "gemini", "gemini-4-hydrogen", None, 1.50, 0.075, 7.50, "list price; $0 on the AI Studio free tier used here"
)
GEMINI_FLASH_LITE = ModelSpec(
    "gemini", "gemini-3.5-flash-lite", None, 0.30, 0.03, 2.50, "list price; $0 on the AI Studio free tier used here"
)


@dataclass(frozen=True)
class Profile:
    name: str
    research: ModelSpec
    strategy: ModelSpec
    judge: ModelSpec  # Partner/CEO critique (G11) - must differ in family from strategy
    verifier: ModelSpec  # claim-evidence entailment (G8) - cheap
    fallback: ModelSpec  # used when the primary provider fails
    notes: str = ""
    # Judge panel for the Partner/CEO sign-off (G11). The first entry chairs: it breaks ties. Empty -> (judge,).
    # Members that share the writer's family are dropped while a cross-family member remains (self-preference).
    judge_panel: tuple[ModelSpec, ...] = ()
    # Independent support verifiers (G8). A claim is removed only when two of them flag it. Empty -> (verifier,).
    support_verifiers: tuple[ModelSpec, ...] = ()
    # Last resort for judge/verifier calls when every judge model is unavailable (quota, outage). It may share
    # the writer's family; such calls are logged as fallbacks, so the self-preference risk is visible.
    judge_fallback: ModelSpec | None = None

    @property
    def panel(self) -> tuple[ModelSpec, ...]:
        return cross_family(self.judge_panel or (self.judge,), self.strategy)

    @property
    def verifiers(self) -> tuple[ModelSpec, ...]:
        return cross_family(self.support_verifiers or (self.verifier,), self.strategy)


def cross_family(specs: tuple[ModelSpec, ...], writer: ModelSpec) -> tuple[ModelSpec, ...]:
    """Prefer judges from a different family than the writer; degrade to whatever is configured."""
    seen: list[ModelSpec] = []
    for s in specs:
        if s not in seen:
            seen.append(s)
    other = [s for s in seen if s.family != writer.family]
    return tuple(other or seen)


PROFILES: dict[str, Profile] = {
    # Default: what the submitted deck was generated with.
    "budget": Profile(
        "budget",
        research=DEEPSEEK_FLASH,
        strategy=DEEPSEEK_FLASH,
        judge=GEMINI_HYDROGEN,
        verifier=GEMINI_FLASH_LITE,
        fallback=GEMINI_FLASH_LITE,
        notes="DeepSeek V4.1 Flash writes; Gemini (different family) judges.",
        judge_panel=(GEMINI_HYDROGEN, GEMINI_FLASH_LITE),
        support_verifiers=(GEMINI_FLASH_LITE, GEMINI_HYDROGEN),
        judge_fallback=DEEPSEEK_FLASH,
    ),
    # Single-provider mode: works with one API key only.
    "deepseek-only": Profile(
        "deepseek-only",
        research=DEEPSEEK_FLASH,
        strategy=DEEPSEEK_FLASH,
        judge=DEEPSEEK_FLASH,
        verifier=DEEPSEEK_FLASH_LOW,
        fallback=DEEPSEEK_FLASH_LOW,
        notes="One key. Judge shares the writer's family, so self-preference risk is higher.",
        judge_panel=(DEEPSEEK_FLASH,),
        support_verifiers=(DEEPSEEK_FLASH_LOW, DEEPSEEK_FLASH),
    ),
}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    profile: Profile = field(default_factory=lambda: PROFILES[os.getenv("HORIZON_PROFILE", "budget")])
    # live: call APIs, read+write cache | replay: cache only, fail on miss | refresh: call APIs, overwrite cache
    llm_mode: str = field(default_factory=lambda: os.getenv("HORIZON_LLM_MODE", "live"))
    # QA refinement loop: iterate until every gate passes, the score plateaus, or this cap is reached.
    max_critique_rounds: int = field(default_factory=lambda: _int("HORIZON_MAX_ROUNDS", 5))
    plateau_patience: int = field(default_factory=lambda: _int("HORIZON_PLATEAU_PATIENCE", 2))
    # Best-of-N storylines scored by the critic panel before the Partner sees the winner.
    ghost_candidates: int = field(default_factory=lambda: _int("HORIZON_GHOST_CANDIDATES", 3))
    debate_rounds: int = field(default_factory=lambda: _int("HORIZON_DEBATE_ROUNDS", 1))
    max_skeleton_rounds: int = 2
    pairwise_tiebreak: bool = True  # both-order pairwise comparison when candidates tie on checklist score
    method_critics_llm: bool = True  # run the LLM items of the method critics (deterministic items always run)
    claim_strength_llm: bool = field(default_factory=lambda: os.getenv("HORIZON_CLAIM_STRENGTH_LLM", "0") == "1")
    headline_polish: bool = True  # LLM polish of the computed headline, rejected if it drops a key fact
    max_parallel: int = 6
    timeout_s: float = 120.0
    # Hard stop per run (paid spend). Raised from $1.50: best-of-N, debate and up to 5 QA rounds add writer calls.
    run_budget_usd: float = field(default_factory=lambda: float(os.getenv("HORIZON_RUN_BUDGET_USD", "5.0")))
    # how many times to wait out an outage of every candidate model before failing a call (llm.structured)
    outage_waves: int = field(default_factory=lambda: int(os.getenv("HORIZON_OUTAGE_WAVES", "3")))
    judge_parallel: int = 3  # concurrent judge/critic calls (free-tier judge APIs rate-limit bursts)
    temperature: float = 0.2

    @property
    def deepseek_key(self) -> str | None:
        return os.getenv("DEEPSEEK_API_KEY") or None

    @property
    def gemini_key(self) -> str | None:
        return os.getenv("GEMINI_API_KEY") or None


SETTINGS = Settings()
