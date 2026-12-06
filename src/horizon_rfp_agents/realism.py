"""KPI realism verdicts - computed from evidence ranges, never chosen by an LLM (gate G7)."""

from __future__ import annotations

from pathlib import Path

import yaml

from .config import DATA
from .state import RFP, KPIAssessment

REALISTIC_MAX = 1.0
STRETCH_MAX = 1.5


GCC_RANGES = DATA / "benchmarks" / "kpi_ranges_gcc.yaml"
_OVERLAYS = {"GCC": GCC_RANGES}


def load_ranges(path: Path | None = None, region: str | None = None) -> dict:
    """Global ranges, or (region set) the global ranges overlaid with regional ones.

    Every returned row carries `geography`: "Global" for the original rows, or the region where a regional range
    replaced it. For KPIs with no regional range the global numbers are kept (labelled Global) and the regional
    context evidence ids and note are appended, so callers can show a clear fallback label.
    """
    base = yaml.safe_load((path or DATA / "benchmarks" / "kpi_ranges.yaml").read_text())
    for r in base.values():
        r.setdefault("geography", "Global")
    overlay_path = _OVERLAYS.get((region or "").upper())
    if not overlay_path:
        return base
    overlay = yaml.safe_load(overlay_path.read_text())
    out = {}
    for kid, row in base.items():
        o = overlay.get(kid)
        row = dict(row)
        if o:
            if "low" in o and "high" in o:
                row.update(
                    low=o["low"],
                    high=o["high"],
                    geography=o.get("geography", region),
                    basis=" ".join(o["basis"].split()),
                )
                row["evidence_ids"] = list(dict.fromkeys(o["evidence_ids"] + row["evidence_ids"]))
            else:
                row["evidence_ids"] = list(dict.fromkeys(row["evidence_ids"] + o.get("evidence_ids", [])))
                note = " ".join(o.get("basis_gcc", "").split())
                row["basis"] = (
                    f"{row['basis']}. [Global benchmark; no {region}-specific range. {region} context: {note}]"
                )
        out[kid] = row
    return out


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
    ranges = ranges or load_ranges(region=rfp.region)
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
                range_geography=r.get("geography", "Global"),
            )
        )
    return out
