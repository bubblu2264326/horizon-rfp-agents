"""KPI realism verdicts - computed from evidence ranges, never chosen by an LLM (gate G7)."""

from __future__ import annotations

from pathlib import Path

import yaml

from .config import DATA
from .state import RFP, KPIAssessment

REALISTIC_MAX = 1.0
STRETCH_MAX = 1.5


def load_ranges(path: Path | None = None) -> dict:
    return yaml.safe_load((path or DATA / "benchmarks" / "kpi_ranges.yaml").read_text())


def verdict(today: float, target: float, realistic_high: float) -> tuple[str, float]:
    need = abs(target - today)
    feasible = abs(realistic_high - today)
    if need == 0:
        return "Realistic", 0.0
    ratio = need / feasible if feasible else float("inf")
    if ratio <= REALISTIC_MAX + 1e-9:
        return "Realistic", ratio
    if ratio < STRETCH_MAX - 1e-9:
        return "Stretch", ratio
    return "Unrealistic", ratio


def assess(rfp: RFP, ranges: dict | None = None) -> list[KPIAssessment]:
    ranges = ranges or load_ranges()
    out = []
    for k in rfp.kpis:
        r = ranges[k.id]
        v, _ = verdict(k.today, k.target, r["high"])
        out.append(
            KPIAssessment(
                kpi_id=k.id,
                name=k.name,
                today=k.today,
                target=k.target,
                unit=k.unit,
                realistic_low=r["low"],
                realistic_high=r["high"],
                verdict=v,
                evidence_ids=r["evidence_ids"],
                rationale=r["basis"],
            )
        )
    return out
