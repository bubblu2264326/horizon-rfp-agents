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
    ),
}


@dataclass
class Settings:
    profile: Profile = field(default_factory=lambda: PROFILES[os.getenv("HORIZON_PROFILE", "budget")])
    # live: call APIs, read+write cache | replay: cache only, fail on miss | refresh: call APIs, overwrite cache
    llm_mode: str = field(default_factory=lambda: os.getenv("HORIZON_LLM_MODE", "live"))
    max_critique_rounds: int = 2
    max_parallel: int = 6
    timeout_s: float = 120.0
    run_budget_usd: float = 1.50  # hard stop per run
    temperature: float = 0.2

    @property
    def deepseek_key(self) -> str | None:
        return os.getenv("DEEPSEEK_API_KEY") or None

    @property
    def gemini_key(self) -> str | None:
        return os.getenv("GEMINI_API_KEY") or None


SETTINGS = Settings()
