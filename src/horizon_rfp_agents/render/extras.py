"""Optional deck inputs produced by other parts of the system: compliance summary and seasonality windows.

Both are read leniently (unknown keys ignored, strings accepted where lists of objects are expected) and
both are optional: when absent the deck renders exactly as before. Schemas are documented in docs/deck.md.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ----------------------------------------------------------------------------- compliance


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ModelUse(_Lenient):
    role: str = ""
    provider: str = ""
    model: str = ""
    region: str = ""
    calls: int | None = None


class DataClass(_Lenient):
    name: str
    classification: str = ""
    handling: str = ""


class Redactions(_Lenient):
    count: int = 0
    types: list[str] = Field(default_factory=list)


class HumanReview(_Lenient):
    stage: str = ""
    reviewer: str = ""
    status: str = ""
    at: str = ""


def _as_objs(v: Any, key: str) -> Any:
    if isinstance(v, str):
        return [{key: v}]
    if isinstance(v, list):
        return [{key: x} if isinstance(x, str) else x for x in v]
    return v


class Compliance(_Lenient):
    models: list[ModelUse] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    data_classes: list[DataClass] = Field(default_factory=list)
    redactions: Redactions = Field(default_factory=Redactions)
    human_review: list[HumanReview] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @field_validator("models", mode="before")
    @classmethod
    def _m(cls, v):
        if isinstance(v, dict):  # {"research": "deepseek-flash", ...} (manifest "models" shape)
            return [{"role": k, "model": m} if isinstance(m, str) else {"role": k, **m} for k, m in v.items()]
        return _as_objs(v, "model")

    @field_validator("regions", mode="before")
    @classmethod
    def _r(cls, v):
        if isinstance(v, str):
            return [v]
        if isinstance(v, dict):
            return [f"{k}: {x}" for k, x in v.items()]
        return [x if isinstance(x, str) else (x.get("name") or x.get("region") or json.dumps(x)) for x in v or []]

    @field_validator("data_classes", mode="before")
    @classmethod
    def _d(cls, v):
        return _as_objs(v, "name")

    @field_validator("human_review", mode="before")
    @classmethod
    def _h(cls, v):
        if isinstance(v, dict):
            v = [v]
        return _as_objs(v, "stage")

    @field_validator("redactions", mode="before")
    @classmethod
    def _red(cls, v):
        if isinstance(v, int):
            return {"count": v}
        if isinstance(v, list):  # [{"type": "email", "count": 3}, ...] or ["email", ...]
            types = [x if isinstance(x, str) else str(x.get("type", "")) for x in v]
            count = sum(int(x.get("count", 1)) if isinstance(x, dict) else 1 for x in v)
            return {"count": count, "types": [t for t in types if t]}
        return v or {}

    @field_validator("frameworks", "notes", mode="before")
    @classmethod
    def _s(cls, v):
        return [v] if isinstance(v, str) else (v or [])

    # -------------------------------------------------------------- views used by the deck
    def approved_reviews(self) -> int:
        return sum(1 for h in self.human_review if h.status.lower() in ("approved", "passed", "signed off", "done"))

    def tiles(self) -> list[dict[str, Any]]:
        return [
            {"value": str(len({m.model for m in self.models if m.model})), "label": "Models used", "hot": False},
            {"value": str(len(self.regions)), "label": "Processing regions", "hot": False},
            {"value": str(self.redactions.count), "label": "Redactions before model calls", "hot": False},
            {
                "value": f"{self.approved_reviews()}/{len(self.human_review)}",
                "label": "Human reviews approved",
                "hot": bool(self.human_review) and self.approved_reviews() < len(self.human_review),
            },
        ]

    def table_rows(self) -> list[list[str]]:
        rows = [["Area", "Detail", "Control / status"]]
        for m in self.models:
            rows.append(["Model", f"{m.role or 'model'}: {m.model}".strip(), f"{m.provider} {m.region}".strip() or "-"])
        if self.regions:
            rows.append(["Regions", ", ".join(self.regions)[:60], "Data residency"])
        for d in self.data_classes:
            rows.append(
                ["Data class", d.name, f"{d.classification} {('- ' + d.handling) if d.handling else ''}".strip()]
            )
        if self.redactions.count or self.redactions.types:
            rows.append(
                ["Redactions", ", ".join(self.redactions.types)[:60] or "-", f"{self.redactions.count} redacted"]
            )
        for h in self.human_review:
            rows.append(["Human review", f"{h.stage} ({h.reviewer})" if h.reviewer else h.stage, h.status or "pending"])
        return rows[:14]

    def hot_rows(self, rows: list[list[str]]) -> list[int]:
        return [
            i for i, r in enumerate(rows) if i and r[0] == "Human review" and r[2].lower() in ("pending", "rejected")
        ]

    def takeaway(self) -> str:
        n, ok = len(self.human_review), self.approved_reviews()
        parts = []
        if self.redactions.count:
            parts.append(f"{self.redactions.count} items redacted before model calls")
        if self.regions:
            parts.append(f"processing limited to {len(self.regions)} listed region(s)")
        if n:
            parts.append(
                f"all {n} human review checkpoints approved"
                if ok == n
                else f"{ok} of {n} human reviews approved, {n - ok} open"
            )
        return ("Controls on record: " + "; ".join(parts) + ".") if parts else "No controls were recorded for this run."

    def summary_bullets(self) -> list[str]:
        out = []
        models = sorted({m.model for m in self.models if m.model})
        if models:
            out.append(f"Models used: {', '.join(models[:4])}{' and others' if len(models) > 4 else ''}.")
        if self.regions:
            out.append(f"Processing regions: {', '.join(self.regions[:4])}.")
        if self.data_classes:
            out.append("Data classes handled: " + ", ".join(d.name for d in self.data_classes[:4]) + ".")
        if self.redactions.count or self.redactions.types:
            t = ", ".join(self.redactions.types[:4])
            out.append(f"{self.redactions.count} items redacted before any model call{(' (' + t + ')') if t else ''}.")
        if self.human_review:
            out.append(f"Human review: {self.approved_reviews()} of {len(self.human_review)} checkpoints approved.")
        if self.frameworks and len(out) < 5:
            out.append("Frameworks considered: " + ", ".join(self.frameworks[:4]) + ".")
        return out[:5] or ["No compliance details were supplied for this run."]


# ----------------------------------------------------------------------------- seasonality


class Window(_Lenient):
    name: str
    start: date
    end: date
    kind: str = "peak"
    note: str = ""


class Seasonality(_Lenient):
    programme_start: date | None = None
    windows: list[Window] = Field(default_factory=list)

    def start(self) -> date:
        if self.programme_start:
            return self.programme_start
        t = date.today()
        return (t.replace(day=1) + timedelta(days=32)).replace(day=1)

    def start_label(self) -> str:
        return self.start().strftime("%b %Y")

    def _m(self, d: date) -> float:
        s = self.start()
        return (d.year - s.year) * 12 + (d.month - s.month) + (d.day - 1) / 30.4

    def span_months(self) -> int:
        if not self.windows:
            return 12
        return int(max(self._m(w.end) for w in self.windows)) + 1

    def month_windows(self, months: int) -> list[dict[str, Any]]:
        out = []
        for w in self.windows:
            a, b = max(0.0, self._m(w.start)), min(float(months), self._m(w.end) + 1 / 30.4)
            if b > a:
                out.append(
                    {
                        "label": w.name,
                        "start": round(a, 2),
                        "end": round(b, 2),
                        "note": w.note,
                        "kind": w.kind,
                        "hot": False,
                    }
                )
        return out

    def tick_labels(self, months: int, every: int) -> list[str]:
        s = self.start()
        out = []
        for m in range(0, months + 1, every):
            y, mo = divmod(s.month - 1 + m, 12)
            out.append(date(s.year + y, mo + 1, 1).strftime("%b %y"))
        return out

    def summary_bullets(self) -> list[str]:
        out = []
        for w in self.windows[:5]:
            span = f"{w.start:%d %b} – {w.end:%d %b %Y}"
            out.append(f"{w.name}: {span}{(' — ' + w.note) if w.note else ''}.")
        return out


def _parse_seasonality(raw: Any) -> Seasonality | None:
    if raw is None:
        return None
    if isinstance(raw, list):
        raw = {"windows": raw}
    try:
        s = Seasonality.model_validate(raw)
    except Exception:
        return None
    return s if s.windows else None


class DeckExtras(BaseModel):
    compliance: Compliance | None = None
    seasonality: Seasonality | None = None


def seasonality_from_facts(facts: dict[str, Any]) -> Seasonality | None:
    """Facts keyed ``season.*`` whose value is a window object {name, start, end, ...}."""
    wins = []
    start = None
    for k, f in facts.items():
        if not k.startswith("season."):
            continue
        v = f.value if hasattr(f, "value") else (f.get("value") if isinstance(f, dict) else None)
        if k == "season.programme_start" and isinstance(v, str):
            start = v
        elif isinstance(v, dict) and {"start", "end"} <= set(v):
            wins.append({"name": v.get("name") or (f.description if hasattr(f, "description") else k), **v})
        elif isinstance(v, list):
            wins += [w for w in v if isinstance(w, dict)]
    return _parse_seasonality({"programme_start": start, "windows": wins}) if wins else None


def load_extras(
    run_dir: Path | None = None, state: dict[str, Any] | None = None, facts: dict | None = None
) -> DeckExtras:
    """Collect optional inputs from the run folder, the pipeline state and the facts table (first found wins)."""
    st = state or {}
    comp_raw = st.get("compliance")
    seas_raw = st.get("seasonality")
    if run_dir is not None:
        if comp_raw is None and (run_dir / "compliance.json").exists():
            comp_raw = json.loads((run_dir / "compliance.json").read_text())
        if seas_raw is None and (run_dir / "seasonality.json").exists():
            seas_raw = json.loads((run_dir / "seasonality.json").read_text())
    comp = None
    if comp_raw is not None:
        if hasattr(comp_raw, "model_dump"):
            comp_raw = comp_raw.model_dump()
        try:
            comp = Compliance.model_validate(comp_raw)
        except Exception:
            comp = None
    if hasattr(seas_raw, "model_dump"):
        seas_raw = seas_raw.model_dump()
    seas = _parse_seasonality(seas_raw) or (seasonality_from_facts(facts) if facts else None)
    return DeckExtras(compliance=comp, seasonality=seas)
