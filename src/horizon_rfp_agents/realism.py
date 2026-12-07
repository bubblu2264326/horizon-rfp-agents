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


# The ranges above are absolute year-3 values worked out for the reference client's baseline (data/rfp/horizon.yaml;
# the GCC brief has the same baseline). The evidence behind them is relative ("waste -20% to -35%", "+4 to +6 pts").
REFERENCE_RFP = DATA / "rfp" / "horizon.yaml"


def _reference_today() -> dict[str, float]:
    return {k["id"]: float(k["today"]) for k in yaml.safe_load(REFERENCE_RFP.read_text())["kpis"]}


def rebase(row: dict, unit: str, today: float, ref_today: float | None) -> dict:
    """Carry an evidence range onto another client's baseline: money scales with it, rates shift by points.
    The reference baseline itself is returned unchanged (no float drift on the shipped brief)."""
    if ref_today is None or today == ref_today:
        return row
    if unit == "$M" and ref_today:
        f = today / ref_today
        lo, hi = row["low"] * f, row["high"] * f
    else:
        d = today - ref_today
        lo, hi = row["low"] + d, row["high"] + d
        if unit == "%":
            lo, hi = min(max(lo, 0.0), 100.0), min(max(hi, 0.0), 100.0)
    note = "[Range carried over from the evidence to this client's baseline"
    note += f" (scaled x{today / ref_today:.2f})]" if unit == "$M" and ref_today else f" ({today - ref_today:+g} pts)]"
    return {**row, "low": round(lo, 2), "high": round(hi, 2), "basis": f"{row['basis']} {note}"}


def assess(rfp: RFP, ranges: dict | None = None) -> list[KPIAssessment]:
    ranges = ranges or load_ranges(region=rfp.region)
    ref = _reference_today()
    out = []
    for k in rfp.kpis:
        r = rebase(ranges[k.id], k.unit, k.today, ref.get(k.id))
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
