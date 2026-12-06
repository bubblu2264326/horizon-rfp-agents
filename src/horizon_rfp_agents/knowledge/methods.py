"""Method & fundamentals library (``data/knowledge/methods.yaml``) and case library (``cases.yaml``).

Typed, validated on load, and queryable by id, category, target artefact (``applies_to``), check type,
verification status or free text - so critics and gates can pull "every code-checkable rule for a KPI"
or "all verified storyline rules" without reading prose.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from .settings import KBSettings


class SourceRef(BaseModel):
    cite: str
    url: str | None = None
    verified: bool = False


class Rule(BaseModel):
    id: str
    rule: str
    check: Literal["code", "llm", "human"]
    applies_to: str
    verified: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    method_id: str = ""  # filled on load


class Method(BaseModel):
    id: str
    name: str
    category: str
    authors: list[str] = Field(default_factory=list)
    summary: str
    sources: list[SourceRef]
    rules: list[Rule]
    extra: dict[str, Any] = Field(default_factory=dict)  # chart_chooser, causes, steps ...

    @model_validator(mode="before")
    @classmethod
    def _collect_extra(cls, data: Any) -> Any:
        if isinstance(data, dict):
            known = set(cls.model_fields)
            extra = {k: v for k, v in data.items() if k not in known}
            data = {k: v for k, v in data.items() if k in known}
            data["extra"] = {**data.get("extra", {}), **extra}
        return data


class CaseMetric(BaseModel):
    metric: str
    model_config = {"extra": "allow"}


class Case(BaseModel):
    id: str
    retailer: str
    sector: str = ""
    geography: str
    year: int | None = None
    situation: str
    intervention: str
    result: str
    metrics: list[CaseMetric] = Field(default_factory=list)
    levers: list[str] = Field(default_factory=list)
    evidence_ids: list[str]
    source: str
    reliability: Literal["A", "B", "C", "D"]
    caveats: str = ""


class Library(BaseModel):
    methods: list[Method]
    cases: list[Case]

    @property
    def rules(self) -> list[Rule]:
        return [r for m in self.methods for r in m.rules]

    def method(self, mid: str) -> Method:
        for m in self.methods:
            if m.id == mid:
                return m
        raise KeyError(mid)

    def find_methods(self, query: str | None = None, category: str | None = None) -> list[Method]:
        out = [m for m in self.methods if not category or m.category == category]
        if query:
            out = [m for m in out if _matches(query, m.id, m.name, m.summary, " ".join(m.authors))]
        return out

    def find_rules(
        self,
        query: str | None = None,
        method: str | None = None,
        applies_to: str | None = None,
        check: str | None = None,
        verified: bool | None = None,
    ) -> list[Rule]:
        out = self.rules
        if method:
            out = [r for r in out if r.method_id == method]
        if applies_to:
            out = [r for r in out if r.applies_to == applies_to]
        if check:
            out = [r for r in out if r.check == check]
        if verified is not None:
            out = [r for r in out if r.verified is verified]
        if query:
            out = [r for r in out if _matches(query, r.id, r.rule)]
        return out

    def find_cases(
        self, query: str | None = None, lever: str | None = None, min_reliability: str | None = None
    ) -> list[Case]:
        out = self.cases
        if lever:
            out = [c for c in out if lever in c.levers]
        if min_reliability:
            out = [c for c in out if c.reliability <= min_reliability.upper()]
        if query:
            out = [c for c in out if _matches(query, c.retailer, c.situation, c.intervention, c.result, c.geography)]
        return out

    def checklist(self, applies_to: str, check: str | None = None) -> str:
        """Plain-text checklist for a critic prompt, e.g. ``checklist("storyline", check="llm")``."""
        rules = self.find_rules(applies_to=applies_to, check=check)
        return "\n".join(f"- [{r.id}] {r.rule}{'' if r.verified else ' (unverified)'}" for r in rules)


def _matches(query: str, *fields: str) -> bool:
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    hay = " ".join(fields).lower()
    return all(w in hay for w in words) if words else True


def load_library(directory: Path | None = None) -> Library:
    d = Path(directory) if directory else KBSettings().methods_dir
    return _load(str(d))


@lru_cache(maxsize=4)
def _load(directory: str) -> Library:
    d = Path(directory)
    raw_m = yaml.safe_load((d / "methods.yaml").read_text())
    raw_c = yaml.safe_load((d / "cases.yaml").read_text()) if (d / "cases.yaml").exists() else {"cases": []}
    methods = [Method.model_validate(m) for m in raw_m["methods"]]
    seen: set[str] = set()
    for m in methods:
        for r in m.rules:
            if r.id in seen:
                raise ValueError(f"duplicate rule id {r.id}")
            seen.add(r.id)
            r.method_id = m.id
    return Library(methods=methods, cases=[Case.model_validate(c) for c in raw_c.get("cases", [])])
