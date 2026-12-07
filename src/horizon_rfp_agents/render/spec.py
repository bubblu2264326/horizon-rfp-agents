"""Deck spec: the single, renderer-neutral description of every slide.

Both renderers (native PPTX and the animated HTML deck) draw *only* from a ``DeckSpec``, so their content
cannot diverge. The spec is built by code from the already-rendered slide text (``slides.json`` shape),
the facts table, the business case and the KPI assessments. No model output reaches a chart: every number
in a visual comes from the business case, the RFP or the realism engine, formatted with the same helpers
as the facts table.

A slide is a list of positioned ``Element`` objects (inches on a 13.333 x 7.5 canvas) plus a build order:
``Element.step`` = 0 is visible from the start, 1..n appear one click at a time (one build per claim).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..facts import money, render_text
from ..rfp import client_short
from ..state import RFP, Fact, KPIAssessment, Slide
from . import theme as T
from .extras import DeckExtras

ElementKind = Literal["text", "rect", "bullets", "table", "chart", "flow", "gantt", "tiles", "capbar"]


class Box(BaseModel):
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


class Element(BaseModel):
    id: str
    kind: ElementKind
    box: Box
    step: int = 0
    role: str = ""  # title | tracker | takeaway | footer | column | visual | caption | decor | ...
    data: dict[str, Any] = Field(default_factory=dict)


class SlideSpec(BaseModel):
    id: str
    index: int
    kind: Literal["title", "content", "appendix"] = "content"
    layout: str = "two_column"
    visual: str | None = None  # the visual the left column / band carries, if any
    section: str = ""
    title: str
    notes: str = ""
    elements: list[Element] = Field(default_factory=list)

    @property
    def steps(self) -> int:
        return max((e.step for e in self.elements), default=0)


class DeckSpec(BaseModel):
    client: str
    title: str
    sections: list[str]
    slides: list[SlideSpec]
    warnings: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


SECTIONS = ["Summary", "Today", "The problem", "Our proposal", "The money", "The plan", "Appendix"]

# chart hint -> section; keyword fallbacks are applied to title + must_prove
_CHART_SECTION = {
    "benchmark_table": "Today",
    "kpi_realism_table": "The problem",
    "kpi_range_chart": "The problem",
    "process_flow": "The problem",
    "benefit_waterfall": "The money",
    "revenue_bridge": "The money",
    "investment_profile": "The money",
    "scenario_table": "The money",
    "scenario_chart": "The money",
    "tornado": "The money",
    "roadmap_table": "The plan",
    "gantt": "The plan",
    "seasonality_timeline": "The plan",
    "traceability_table": "Appendix",
    "compliance_summary": "Appendix",
}
_KW_SECTION = [
    (("appendix", "traceab", "trace to"), "Appendix"),
    (("executive summary", "governing thought"), "Summary"),
    (("benchmark", "peer"), "Today"),
    (("root cause", "stockout", "begin in", "unrealistic", "realism"), "The problem"),
    (("npv", "invest", "payback", "business case", "run-rate", "value at stake"), "The money"),
    (("roadmap", "gate", "risk", "decision", "assumption", "pilot readout"), "The plan"),
    (("lever", "sequence", "approach", "data spine", "quick", "pilot"), "Our proposal"),
]

_ROOT_CAUSE = re.compile(r"root cause|stockouts? and waste|where the loss|begin in|supply chain|upstream", re.I)


def _section(sd: dict[str, Any]) -> str:
    if sd.get("layout") == "title":
        return ""
    if sd.get("chart") in _CHART_SECTION:
        return _CHART_SECTION[sd["chart"]]
    for blob in (sd.get("title", "").lower(), sd.get("must_prove", "").lower()):
        for words, sec in _KW_SECTION:
            if any(w in blob for w in words):
                return sec
    return "Our proposal"


def slide_dict(slide: Slide, facts: dict[str, Fact]) -> dict[str, Any]:
    """A pipeline ``Slide`` (with {{fact}} placeholders) -> the rendered ``slides.json`` shape."""
    from ..facts import PLACEHOLDER

    c = slide.content
    r = lambda t: render_text(t or "", facts)[0]
    texts = [c.title, c.takeaway, c.right.heading, *c.right.bullets]
    if c.left:
        texts += [c.left.heading, *c.left.bullets]
    keys = sorted({k for t in texts for k in PLACEHOLDER.findall(t or "")})
    return {
        "id": slide.id,
        "title": r(c.title),
        "layout": slide.plan.layout,
        "chart": slide.plan.chart,
        "left": {"heading": r(c.left.heading), "bullets": [r(b) for b in c.left.bullets]} if c.left else None,
        "right": {"heading": r(c.right.heading), "bullets": [r(b) for b in c.right.bullets]},
        "takeaway": r(c.takeaway),
        "evidence_ids": list(c.evidence_ids),
        "assumption_flags": [r(a) for a in c.assumption_flags],
        "requirement_ids": list(slide.plan.requirement_ids),
        "must_prove": r(slide.plan.must_prove),
        "facts": [
            {
                "key": k,
                "display": facts[k].display,
                "provenance": facts[k].provenance,
                "description": facts[k].description,
            }
            for k in keys
            if k in facts
        ],
        "notes": r(c.speaker_notes),
    }


def _f(v: float, unit: str) -> str:
    if unit == "$M":
        return money(v, 1 if abs(v) % 1 else 0)
    return f"{v:g}%" if unit == "%" else f"{v:g} {unit}"


class SpecBuilder:
    """Turns rendered slide dicts + model outputs into a positioned ``DeckSpec``."""

    def __init__(
        self,
        slides: list[dict[str, Any]],
        rfp: RFP,
        facts: dict[str, Fact],
        bc: dict[str, Any],
        kpis: list[KPIAssessment],
        ev: Any,
        extras: DeckExtras | None = None,
    ):
        self.sd, self.rfp, self.f, self.bc, self.kpis, self.ev = slides, rfp, facts, bc, kpis, ev
        self.x = extras or DeckExtras()
        self.warnings: list[str] = []
        self._n = 0

    # ------------------------------------------------------------------ helpers
    def _id(self, sid: str, name: str) -> str:
        self._n += 1
        return f"{sid}-{name}-{self._n}"

    def fd(self, key: str, default: str = "n/a") -> str:
        return self.f[key].display if key in self.f else default

    # ------------------------------------------------------------------ entry
    def build(self) -> DeckSpec:
        dicts = list(self.sd)
        appendix = self._appendix_dicts()
        max_slides = int(self.rfp.deck.get("max_slides", 15))
        for a in appendix:
            if len(dicts) < max_slides:
                dicts.append(a)
            else:
                self.warnings.append(
                    f"{a['id']} ({a['chart']}) not added: deck already at the {max_slides}-slide cap; "
                    "its content is carried by other slides where possible"
                )
        total = len(dicts)
        slides = []
        for i, sd in enumerate(dicts, 1):
            if sd.get("layout") == "title":
                slides.append(self._title_slide(sd, i))
            else:
                slides.append(self._content_slide(sd, i, total))
        used = [s for s in SECTIONS if any(sl.section == s for sl in slides)]
        title = slides[0].title if slides else self.rfp.client
        return DeckSpec(
            client=self.rfp.client,
            title=title,
            sections=used,
            slides=slides,
            warnings=self.warnings,
            meta={"rfp_version": self.rfp.version, "slide_count": total},
        )

    def _appendix_dicts(self) -> list[dict[str, Any]]:
        out = []
        n = len(self.sd)
        if self.x.compliance is not None:
            out.append(
                {
                    "id": f"S{n + len(out) + 1:02d}",
                    "layout": "table_left",
                    "chart": "compliance_summary",
                    "title": self.x.compliance.title(),
                    "left": None,
                    "right": {
                        "heading": "What the run log records",
                        "bullets": self.x.compliance.summary_bullets(),
                    },
                    "takeaway": self.x.compliance.takeaway(),
                    "_sources": self.x.compliance.sources(),
                    "evidence_ids": [],
                    "assumption_flags": [],
                    "requirement_ids": [],
                    "must_prove": "Compliance appendix",
                    "notes": "Compliance summary generated from compliance.json by code.",
                    "facts": [],
                    "_appendix": True,
                }
            )
        if self.x.seasonality is not None and self.x.seasonality.windows:
            out.append(
                {
                    "id": f"S{n + len(out) + 1:02d}",
                    "layout": "chart_left",
                    "chart": "seasonality_timeline",
                    "title": "Peak trading windows sit across the programme timeline and shape go-live timing",
                    "left": None,
                    "right": {
                        "heading": "Peak windows supplied by research",
                        "bullets": self.x.seasonality.summary_bullets(),
                    },
                    "takeaway": "Schedule go-lives and pilot measurement around the shaded peak windows.",
                    "_sources": "Sources: seasonality facts supplied by the research agent (dates as provided)",
                    "evidence_ids": [],
                    "assumption_flags": [],
                    "requirement_ids": [],
                    "must_prove": "Seasonality timeline",
                    "notes": "Seasonality windows supplied by the research facts; dates as provided.",
                    "facts": [],
                    "_appendix": True,
                }
            )
        return out

    # ------------------------------------------------------------------ title slide
    def _title_slide(self, sd: dict[str, Any], idx: int) -> SlideSpec:
        sid = sd["id"]
        el: list[Element] = []
        add = lambda kind, box, step=0, role="", **data: el.append(
            Element(id=self._id(sid, role or kind), kind=kind, box=Box(**box), step=step, role=role, data=data)
        )
        add("rect", {"x": 0, "y": 0, "w": T.SLIDE_W, "h": T.SLIDE_H}, role="background", fill=T.NAVY)
        add("rect", {"x": T.MARGIN, "y": 1.2, "w": 0.9, "h": 0.055}, role="decor", fill=T.ACCENT)
        add(
            "text",
            {"x": T.MARGIN, "y": 1.4, "w": 8.0, "h": 2.0},
            role="title",
            text=sd["title"],
            size=32,
            bold=True,
            color=T.WHITE,
        )
        right = sd.get("right") or {}
        add(
            "text",
            {"x": T.MARGIN, "y": 3.5, "w": 8.0, "h": 0.5},
            role="subtitle",
            text=right.get("heading", ""),
            size=16,
            color=T.TITLE_ACCENT,
        )
        add(
            "bullets",
            {"x": T.MARGIN, "y": 4.1, "w": 7.9, "h": 2.2},
            step=1,
            role="column",
            heading="",
            bullets=right.get("bullets", []),
            size=14,
            color=T.WHITE,
            marker="—",
            marker_color=T.TITLE_ACCENT,
        )
        # KPI ask at a glance: today -> target, the stated ambition (grey-first: no verdict colour here)
        rows = []
        for k in self.rfp.kpis:
            rows.append({"label": k.name, "value": f"{_f(k.today, k.unit)} → {_f(k.target, k.unit)}"})
        add(
            "rect",
            {"x": 8.9, "y": 1.2, "w": 3.93, "h": 5.0},
            step=2,
            role="panel",
            fill=T.NAVY_SOFT,
            group="ask",
        )
        add(
            "text",
            {"x": 9.1, "y": 1.35, "w": 3.5, "h": 0.4},
            step=2,
            role="panel-title",
            text="What the client asked for",
            size=13,
            bold=True,
            color=T.TITLE_ACCENT,
            group="ask",
        )
        add(
            "tiles",
            {"x": 9.1, "y": 1.85, "w": 3.55, "h": 4.2},
            step=2,
            role="kpi-list",
            mode="list",
            tiles=[{"value": r["value"], "label": r["label"], "hot": False} for r in rows],
            color=T.WHITE,
            group="ask",
        )
        add(
            "text",
            {"x": T.MARGIN, "y": 6.55, "w": 12.0, "h": 0.45},
            step=3,
            role="takeaway",
            text=sd.get("takeaway", ""),
            size=13,
            bold=True,
            color=T.WHITE,
        )
        add(
            "text",
            {"x": T.MARGIN, "y": 7.05, "w": 12.3, "h": 0.3},
            role="footer",
            text="Generated by a 3-agent system (Research - Strategy - QA). Every number traces to the evidence "
            f"pack, the client RFP or the business-case model. RFP version {self.rfp.version}.",
            size=8,
            color=T.MUTED_ON_NAVY,
        )
        return SlideSpec(
            id=sid,
            index=idx,
            kind="title",
            layout="title",
            section="",
            title=sd["title"],
            notes=sd.get("notes", ""),
            elements=el,
        )

    # ------------------------------------------------------------------ content slides
    def _content_slide(self, sd: dict[str, Any], idx: int, total: int) -> SlideSpec:
        sid = sd["id"]
        section = _section(sd)
        el: list[Element] = []

        def add(kind, box, step=0, role="", **data):
            e = Element(id=self._id(sid, role or kind), kind=kind, box=Box(**box), step=step, role=role, data=data)
            el.append(e)
            return e

        self._chrome(sd, idx, total, section, add)

        chart = sd.get("chart")
        layout = sd.get("layout", "two_column")
        left, right = sd.get("left"), sd.get("right") or {"heading": "", "bullets": []}
        visual = None
        step = 1
        top, bottom = T.CONTENT_Y, T.CONTENT_BOTTOM

        if layout in ("chart_left", "table_left") and chart:
            visual = chart
            wide = chart == "traceability_table"
            vw = 7.3 if wide else T.COL_W
            vbox = {"x": T.MARGIN, "y": top, "w": vw, "h": bottom - top}
            self._visual(sid, chart, vbox, step, add)
            rxx = T.MARGIN + vw + T.GUTTER if wide else T.rx()
            rw = T.SLIDE_W - T.MARGIN - rxx
            step += 1
            self._column(add, right, {"x": rxx, "y": top, "w": rw, "h": bottom - top}, step)
            add(
                "rect",
                {"x": rxx - T.GUTTER / 2, "y": top, "w": 0.01, "h": bottom - top - 0.1},
                role="decor",
                fill=T.GREY_200,
            )
        else:
            band = self._band_for(sd)
            col_top = top
            if band:
                kind, bh = band
                fits = self._columns_fit(left, right, bottom - (top + bh + 0.15))
                if fits:
                    visual = kind
                    self._visual(
                        sid, kind, {"x": T.MARGIN, "y": top, "w": T.SLIDE_W - 2 * T.MARGIN, "h": bh}, step, add, sd
                    )
                    step += 1
                    col_top = top + bh + 0.15
                else:
                    self.warnings.append(f"{sid}: {kind} band dropped - text would not fit beside it")
            h = bottom - col_top
            if left:
                self._column(add, left, {"x": T.lx(), "y": col_top, "w": T.COL_W, "h": h}, step)
                step += 1
            self._column(add, right, {"x": T.rx(), "y": col_top, "w": T.COL_W, "h": h}, step)
            add(
                "rect",
                {"x": T.MARGIN + T.COL_W + T.GUTTER / 2, "y": col_top, "w": 0.01, "h": h - 0.1},
                role="decor",
                fill=T.GREY_200,
            )
        step += 1
        # takeaway band: the so-what lands last
        add(
            "rect",
            {"x": T.MARGIN, "y": T.TAKEAWAY_Y, "w": T.SLIDE_W - 2 * T.MARGIN, "h": T.TAKEAWAY_H},
            step,
            "takeaway-band",
            fill=T.NAVY,
            group="takeaway",
        )
        add(
            "text",
            {"x": T.MARGIN + 0.15, "y": T.TAKEAWAY_Y, "w": T.SLIDE_W - 2 * T.MARGIN - 0.3, "h": T.TAKEAWAY_H},
            step,
            "takeaway",
            text="So what:  " + sd.get("takeaway", ""),
            size=self._fit_size(
                "So what:  " + sd.get("takeaway", ""),
                T.SLIDE_W - 2 * T.MARGIN - 0.4,
                T.TAKEAWAY_H - 0.06,
                12.5,
                10,
                bold=True,
            ),
            bold=True,
            color=T.WHITE,
            anchor="m",
            group="takeaway",
        )
        notes = sd.get("notes", "")
        if sd.get("requirement_ids"):
            notes += "\n\nRequirements: " + ", ".join(sd["requirement_ids"])
        if sd.get("must_prove") and not sd.get("_appendix"):
            notes += "\nMust prove: " + sd["must_prove"]
        return SlideSpec(
            id=sid,
            index=idx,
            kind="appendix" if section == "Appendix" else "content",
            layout=layout,
            visual=visual,
            section=section,
            title=sd["title"],
            notes=notes.strip(),
            elements=el,
        )

    def _chrome(self, sd, idx, total, section, add) -> None:
        add("rect", {"x": 0, "y": 0, "w": T.SLIDE_W, "h": 0.1}, role="decor", fill=T.NAVY)
        # tracker: where we are in the story
        secs = [s for s in SECTIONS if s != "Summary"]
        x = T.MARGIN
        chips = [{"label": s, "on": s == section} for s in secs]
        add("tiles", {"x": x, "y": 0.16, "w": 8.4, "h": 0.24}, role="tracker", mode="tracker", tiles=chips)
        add(
            "text",
            {"x": T.SLIDE_W - 2.8, "y": 0.14, "w": 2.3, "h": 0.25},
            role="client",
            text=f"{self.rfp.client} | {sd['id']}",
            size=8,
            color=T.GREY_700,
            align="r",
        )
        size = self._fit_size(sd["title"], T.SLIDE_W - 2 * T.MARGIN - 0.1, T.TITLE_H - 0.06, 24, 18, bold=True)
        add(
            "text",
            {"x": T.MARGIN, "y": T.TITLE_Y, "w": T.SLIDE_W - 2 * T.MARGIN, "h": T.TITLE_H},
            role="title",
            text=sd["title"],
            size=size,
            bold=True,
            color=T.NAVY,
            anchor="m",
        )
        if sd.get("chart") in (
            "benefit_waterfall",
            "investment_profile",
            "scenario_table",
            "tornado",
            "revenue_bridge",
        ):
            add(
                "text",
                {"x": T.SLIDE_W - 4.45, "y": 0.14, "w": 1.55, "h": 0.24},
                role="sticker",
                text="MODELLED IN CODE",
                size=8,
                bold=True,
                color=T.GREY_700,
                align="c",
                anchor="m",
                line=T.GREY_500,
            )
        # footer: sources + assumption flags (the leave-behind must read without the presenter)
        srcs = []
        for e in sd.get("evidence_ids", []):
            ev = self.ev.get(e) if self.ev is not None else None
            if ev:
                srcs.append(f"{e} {ev.short_cite()}")
        foot = ("Sources: " + "; ".join(srcs)) if srcs else "Sources: client RFP; business-case model"
        if sd.get("_sources"):
            foot = sd["_sources"]
        flags = list(sd.get("assumption_flags", []))
        fw, fh = T.SLIDE_W - 2 * T.MARGIN - 0.7, 7.38 - T.FOOTER_Y
        shown = len(flags)
        while True:
            text = foot
            if flags[:shown]:
                text += "   |   ⚠ Assumptions / data gaps: " + "; ".join(flags[:shown])
                if shown < len(flags):
                    text += f" (+{len(flags) - shown} more in notes)"
            if T.text_height_in([text], 8, fw - 0.1) <= fh or shown == 0:
                break
            shown -= 1
        if shown < len(flags):
            self.warnings.append(
                f"{sd['id']}: {len(flags) - shown} assumption flags moved to speaker notes (footer full)"
            )
            sd["notes"] = sd.get("notes", "") + "\n\nFurther assumptions: " + "; ".join(flags[shown:])
        add(
            "text",
            {"x": T.MARGIN, "y": T.FOOTER_Y, "w": fw, "h": fh},
            role="footer",
            text=text,
            size=8,
            color=T.GREY_700,
        )
        add(
            "text",
            {"x": T.SLIDE_W - 1.0, "y": 7.05, "w": 0.5, "h": 0.3},
            role="page",
            text=f"{idx}/{total}",
            size=8,
            color=T.GREY_700,
            align="r",
        )

    def _fit_size(self, text: str, w: float, h: float, hi: float, lo: float, bold: bool = False) -> float:
        s = hi
        while s > lo and T.text_height_in([text], s, w, bold) > h:
            s -= 0.5
        return s

    @staticmethod
    def _heading_fit(heading: str, w: float) -> tuple[float, float]:
        """(heading size pt, header height in) - one line if it fits at >= 11.5pt, else two lines."""
        if not heading:
            return 13.5, 0.0
        for size in (13.5, 12.5, 11.5):
            if T.wrap_lines(heading, size, w - 0.12, bold=True) == 1:
                return size, 0.55
        return 12.0, 0.78

    def _column_size(self, block: dict[str, Any] | None, h: float, w: float = T.COL_W) -> float | None:
        if not block:
            return 12.0
        bullets = block.get("bullets", [])
        _, head_h = self._heading_fit(block.get("heading", ""), w)
        for size in (12.0, 11.5, 11.0, 10.5, 10.0):
            need = head_h + 0.05 + T.text_height_in(bullets, size, w - 0.45, space_after_pt=6)
            if need <= h:
                return size
        return None

    def _columns_fit(self, left, right, h) -> bool:
        return self._column_size(left, h) is not None and self._column_size(right, h) is not None

    def _column(self, add, block: dict[str, Any], box: dict[str, float], step: int) -> None:
        size = self._column_size(block, box["h"], box["w"])
        if size is None:
            size = 10.0
            self.warnings.append(f"column '{block.get('heading', '')[:40]}' exceeds its box at 10pt")
        hs, hh = self._heading_fit(block.get("heading", ""), box["w"])
        add(
            "bullets",
            box,
            step,
            "column",
            heading=block.get("heading", ""),
            heading_size=hs,
            head_h=hh,
            bullets=block.get("bullets", []),
            size=size,
            color=T.INK,
            marker="■",
            marker_color=T.ACCENT,
        )

    # ------------------------------------------------------------------ visual selection
    def _band_for(self, sd: dict[str, Any]) -> tuple[str, float] | None:
        if sd.get("chart") == "process_flow" or _ROOT_CAUSE.search(sd.get("title", "")):
            return ("process_flow", 1.55)
        if len(self._tiles(sd)) >= 2:
            return ("fact_tiles", 1.05)
        return None

    def _tiles(self, sd: dict[str, Any]) -> list[dict[str, Any]]:
        texts = [sd.get("takeaway", ""), sd.get("title", "")]
        for side in ("left", "right"):
            if sd.get(side):
                texts += sd[side]["bullets"]
        blob = " ".join(texts)
        cands = []
        for fct in sd.get("facts", []):
            if fct["provenance"] not in ("business_case", "rfp", "realism"):
                continue
            disp = fct["display"]
            if len(disp) > 12 or not re.search(r"[$%]|\d", disp) or fct["key"].startswith("c.months"):
                continue
            pos = blob.find(disp)
            if pos < 0:
                continue
            pri = 0 if fct["provenance"] == "business_case" else 1
            cands.append((pos, pri, fct))
        cands.sort(key=lambda t: (t[0], t[1]))
        seen, out = set(), []
        take = sd.get("takeaway", "")
        for _pos, _pri, fct in cands:
            if fct["display"] in seen:
                continue
            seen.add(fct["display"])
            out.append(
                {
                    "value": fct["display"],
                    "label": fct["description"],
                    "hot": False,
                    "in_takeaway": fct["display"] in take,
                }
            )
            if len(out) == 4:
                break
        for t in out:  # one highlight: the first number the takeaway relies on
            if t.pop("in_takeaway"):
                t["hot"] = True
                break
        for t in out:
            t.pop("in_takeaway", None)
        return out

    def _visual(
        self, sid: str, kind: str, box: dict[str, float], step: int, add, sd: dict[str, Any] | None = None
    ) -> None:
        fn = getattr(self, f"_v_{kind}", None)
        if fn is None:
            add("text", box, step, "visual", text=f"[visual '{kind}' unavailable]", size=11, color=T.GREY_700)
            self.warnings.append(f"{sid}: unknown visual '{kind}'")
            return
        fn(box, step, add, sd)

    def _caption(self, add, box, step, text, h=0.42):
        add(
            "text",
            {"x": box["x"], "y": box["y"] + box["h"] - h, "w": box["w"], "h": h},
            step,
            "caption",
            text=text,
            size=9,
            color=T.GREY_700,
        )

    # ------------------------------------------------------------------ visuals
    def _v_fact_tiles(self, box, step, add, sd):
        add("tiles", box, step, "visual", mode="tiles", tiles=self._tiles(sd))

    def _v_process_flow(self, box, step, add, sd=None):
        p = self.rfp.profile
        k = {kp.id: kp for kp in self.rfp.kpis}

        def kv(kid):
            kp = k.get(kid)
            return _f(kp.today, kp.unit) if kp else None

        title = (sd or {}).get("title", "")
        focus = re.split(r"\bnot\b|\brather than\b", title, flags=re.I)[0].lower()
        stages = [
            {"key": "supplier", "label": "Suppliers", "sub": f"{p.get('suppliers', '')} suppliers"},
            {"key": "dc", "label": "Distribution centres", "sub": f"{p.get('distribution_centres', '')} DCs"},
            {"key": "store", "label": "Store ordering", "sub": f"{p.get('stores', '')} stores"},
            {"key": "shelf", "label": "Shelf", "sub": f"{p.get('skus', 0):,} SKUs" if p.get("skus") else ""},
        ]
        words = {
            "supplier": ("supplier", "upstream"),
            "dc": ("distribution", " dc"),
            "store": ("store", "order", "record"),
            "shelf": ("shelf", "stockout", "waste"),
        }
        for s in stages:
            s["hot"] = any(w in focus for w in words[s["key"]])
        pains = []
        if kv("K-OTD"):
            pains.append({"at": 0.5, "label": "Supplier on-time", "value": kv("K-OTD"), "kind": "lead time"})
        if kv("K-INV"):
            inv = kv("K-INV")
            days = self.fd("br.inv_days", "")
            pains.append(
                {"at": 1, "label": "Inventory held", "value": inv + (f" · {days}" if days else ""), "kind": "stock"}
            )
        if kv("K-FA"):
            pains.append({"at": 2, "label": "Forecast accuracy", "value": kv("K-FA"), "kind": "forecast error"})
        if kv("K-OSA"):
            pains.append({"at": 3, "label": "On-shelf availability", "value": kv("K-OSA"), "kind": "stockouts"})
        if kv("K-LOST"):
            pains.append({"at": 3, "label": "Lost sales", "value": kv("K-LOST"), "kind": "stockouts"})
        if kv("K-WASTE"):
            pains.append({"at": 2.5, "label": "Waste", "value": kv("K-WASTE"), "kind": "waste"})
        for pn in pains:
            near = [stages[int(pn["at"])]["hot"], stages[min(3, int(pn["at"] + 0.5))]["hot"]]
            pn["hot"] = all(near)
        sw, lefts, xs = T.flow_layout(box["w"], len(stages), [pn["at"] for pn in pains])
        for st, left in zip(stages, lefts, strict=True):
            st["x"] = round(left, 3)
        for pn, x in zip(pains, xs, strict=True):
            pn["x"] = round(x, 3)
        add(
            "flow",
            box,
            step,
            "visual",
            stages=stages,
            pains=pains,
            stage_w=round(sw, 3),
            caption=f"Stock flows left to right; figures are {client_short(self.rfp)} today (RFP).",
        )

    def _v_kpi_realism_table(self, box, step, add, sd=None):
        """Bullet/range chart: for each KPI, how much of the required move the evidence supports."""
        cats, base, rng, gap, labels, colours = [], [], [], [], [], []
        order = {"Unrealistic": 0, "Stretch": 1, "Realistic": 2}
        for k in sorted(self.kpis, key=lambda k: order.get(k.verdict, 3)):
            req = k.target - k.today
            if not req:
                continue
            a, b = sorted([(k.realistic_low - k.today) / req * 100, (k.realistic_high - k.today) / req * 100])
            a, b = max(0.0, a), max(0.0, b)
            top = max(b, 100.0)
            cats.append(f"{k.name}  {_f(k.today, k.unit)} → {_f(k.target, k.unit)}")
            base.append(round(a, 1))
            rng.append(round(max(b - a, 1.0), 1))
            gap.append(round(max(top - max(b, a + 1.0), 0.0), 1))
            lo_v, hi_v = sorted([k.realistic_low, k.realistic_high])
            labels.append(f"{_f(lo_v, k.unit)}–{_f(hi_v, k.unit)} · {k.verdict}")
            colours.append(
                T.ACCENT if k.verdict == "Unrealistic" else (T.GREY_700 if k.verdict == "Stretch" else T.GREY_900)
            )
        ch = box["h"] - 0.5
        axis_max = max(100.0, max((b + r for b, r in zip(base, rng, strict=True)), default=100.0))
        # Put each label where it fits: in the grey gap, left of the bar (on the hidden base) or inside the bar.
        plot_w = box["w"] - 2.5
        pos = []
        for i, lab in enumerate(labels):
            need = T.text_width_in(lab, 8.5, True) + 0.15
            room = {k: v / axis_max * plot_w for k, v in (("gap", gap[i]), ("base", base[i]), ("range", rng[i]))}
            fit = [k for k in ("gap", "base", "range") if room[k] >= need]
            if not fit:
                labels[i] = lab.split(" · ")[-1]
                need = T.text_width_in(labels[i], 8.5, True) + 0.15
                fit = [k for k in ("gap", "base", "range") if room[k] >= need] or [max(room, key=room.get)]
            pos.append(fit[0])
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": ch},
            step,
            "visual",
            type="range_bar",
            categories=cats,
            series=[
                {"name": "base", "values": base, "hidden": True},
                {"name": "Evidence-backed range", "values": rng, "colors": colours, "labels": labels, "label_pos": pos},
                {"name": "Remaining gap to target", "values": gap, "color": T.GREY_200},
            ],
            axis_min=0,
            axis_max=axis_max,
            number_format='0"%"',
            ref_line={"value": 100, "label": "Stated target"},
            legend=False,
            axis_title="% of the required move that evidence supports by year 3 (target = 100%)",
        )
        self._caption(
            add,
            box,
            step,
            "Bar = evidence-backed year-3 range as a share of the move the target needs; accent = Unrealistic. "
            "Verdict computed in code (≤1.0× Realistic, <1.5× Stretch, ≥1.5× Unrealistic).",
            0.48,
        )

    _v_kpi_range_chart = _v_kpi_realism_table

    BENCHMARKS: list = [  # noqa: RUF012 - (metric, horizon value fn, [evidence ids])
        (
            "Waste, % of sales",
            lambda s: f"{s.rfp.kpis[2].today / s.rfp.profile['revenue_usd_m'] * 100:.1f}%",
            ["DB-11"],
        ),
        (
            "Lost sales to stockouts, % of sales",
            lambda s: f"{s.rfp.kpis[3].today / s.rfp.profile['revenue_usd_m'] * 100:.1f}%",
            ["DB-22"],
        ),
        ("On-shelf availability", lambda s: f"{s.rfp.kpis[6].today:g}%", ["DB-23", "DB-23b"]),
        ("Inventory cover, days at cost", lambda s: s.fd("br.inv_days"), ["DB-08", "DB-09"]),
        ("Supplier on-time delivery", lambda s: f"{s.rfp.kpis[7].today:g}%", ["DB-60"]),
        ("Gross margin", lambda s: f"{s.rfp.kpis[1].today:g}%", ["DB-03", "DB-78"]),
    ]

    def _v_benchmark_table(self, box, step, add, sd=None):
        from ..facts import ev_display

        rows = [["Metric", client_short(self.rfp), "Benchmark", "Source"]]
        hot = []
        blob = ((sd or {}).get("title", "") + " " + (sd or {}).get("takeaway", "")).lower()
        for label, hv, ids in self.BENCHMARKS:
            try:
                horizon = hv(self)
            except (IndexError, KeyError, ZeroDivisionError):
                horizon = "n/a"
            evs = [self.ev.get(i) for i in ids if self.ev is not None and self.ev.get(i)]
            if not evs:
                rows.append([label, horizon, "data gap", "-"])
            else:
                rows.append(
                    [
                        label,
                        horizon,
                        " / ".join(ev_display(e) for e in evs),
                        "; ".join(f"{e.id} {e.publisher.split('(')[0].strip()[:22]} {e.year}" for e in evs),
                    ]
                )
            key = label.split(",")[0].split()[0].lower()  # "inventory", "supplier", ...
            if key in blob and key not in ("on-shelf",):
                hot.append(len(rows) - 1)
        add(
            "table",
            {"x": box["x"], "y": box["y"] + 0.05, "w": box["w"], "h": 0.52 * len(rows)},
            step,
            "visual",
            rows=rows,
            col_w=[1.85, 0.85, 1.25, 2.0],
            size=9.5,
            hot_rows=hot,
            hot_col=1,
        )
        self._caption(
            add,
            box,
            step,
            "Accent = the gaps the title calls out. OSA benchmark: ECR average / 'Shelf Leaders' (self-reported). "
            "Peer inventory days: Kroger / Albertsons. Supplier figure is a 2017 US estimate (reliability C).",
            0.6,
        )

    def _v_benefit_waterfall(self, box, step, add, sd=None):
        b = self.bc["scenarios"]["base"]["lever_flows"]
        names = {"L1": "Waste reduction", "L2": "Lost-sales margin", "L3H": "Holding cost", "L4": "Store labour"}
        labels, vals = [], []
        for lid, nm in names.items():
            v = b.get(lid, [0])[-1]
            if v:
                labels.append(nm)
                vals.append(round(v, 2))
        total = round(sum(vals), 2)
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"] - 0.55},
            step,
            "visual",
            type="waterfall",
            categories=[*labels, "Yr-3 profit run-rate"],
            steps=vals,
            total=total,
            colors=[T.GREY_500] * len(vals) + [T.ACCENT],
            number_format='"$"#,##0.0"M"',
            value_prefix="$",
            value_suffix="M",
            decimals=1,
        )
        self._caption(
            add,
            box,
            step,
            f"Plus one-off inventory cash release of {self.fd('lv.L3.total')} (not profit; counted once). "
            "Forecast accuracy, OSA and supplier OTIF are enablers valued at $0 to avoid double counting.",
            0.55,
        )

    def _v_revenue_bridge(self, box, step, add, sd=None):
        b = self.bc["bridges"]["revenue"]
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"] - 0.4},
            step,
            "visual",
            type="waterfall",
            categories=["Today", "Market growth (no credit)", "Lost-sales recovery", "Year 3 (base)"],
            start=round(b["start"], 1),
            steps=[round(b["market_growth_deadweight"], 1), round(b["lost_sales_recovered"], 1)],
            total=round(b["start"] + b["market_growth_deadweight"] + b["lost_sales_recovered"], 1),
            colors=[T.GREY_500, T.GREY_300, T.ACCENT, T.GREY_700],
            number_format='"$"#,##0"M"',
            value_prefix="$",
            value_suffix="M",
            decimals=0,
            ref_line={"value": b["target"], "label": f"Target {money(b['target'], 0)}"},
        )
        self._caption(
            add,
            box,
            step,
            f"Target {money(b['target'], 0)}: gap {money(b['gap'], 0)} remains after programme + market.",
            0.4,
        )

    def _gate_spend(self) -> dict[str, list[float]]:
        """Base-case spend per funding gate and year, contingency allocated pro rata (as in the facts table)."""
        lines = self.bc["scenarios"]["base"]["cost_lines"]
        cont = next((ln for ln in lines if ln["id"] == "CO-CONT"), None)
        base_lines = [ln for ln in lines if ln["id"] != "CO-CONT"]
        sub = sum(sum(ln["by_year"]) for ln in base_lines) or 1.0
        rate = sum(cont["by_year"]) / sub if cont else 0.0
        out: dict[str, list[float]] = {}
        for ln in base_lines:
            g = ln.get("gate") or "G0"
            out.setdefault(g, [0.0] * len(ln["by_year"]))
            for i, v in enumerate(ln["by_year"]):
                out[g][i] += v * (1 + rate)
        return dict(sorted(out.items()))

    def _v_investment_profile(self, box, step, add, sd=None):
        spend = self._gate_spend()
        years = len(next(iter(spend.values()), [0, 0, 0]))
        names = {
            "G0": "Committed at start (G0)",
            "G1": "Released after pilot readout (G1)",
            "G2": "Released after wave 1 (G2)",
        }
        series = []
        for g, vals in spend.items():
            if g == "G0":
                colours = [T.ACCENT] + [T.GREY_700] * (years - 1)
            else:
                colours = [T.GREY_300 if g == "G1" else T.GREY_200] * years
            series.append({"name": names.get(g, g), "values": [round(v, 2) for v in vals], "colors": colours})
        ch_h = box["h"] - 1.45
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": ch_h},
            step,
            "visual",
            type="stacked_column",
            categories=[f"Year {i + 1}" for i in range(years)],
            series=series,
            number_format='"$"0.0"M"',
            value_prefix="$",
            value_suffix="M",
            decimals=2,
            legend=True,
        )
        cap = float(self.bc.get("cap_usd_m", 0) or 0)
        g0, g1 = sum(spend.get("G0", [])), sum(v for g, vals in spend.items() if g != "G0" for v in vals)
        y1 = spend.get("G0", [0])[0]
        add(
            "capbar",
            {"x": box["x"], "y": box["y"] + ch_h + 0.1, "w": box["w"], "h": 0.85},
            step,
            "visual-cap",
            cap=cap,
            cap_label=f"Cap {self.fd('c.budget_cap', money(cap, 0))}",
            segments=[
                {"label": f"Ask now {self.fd('bc.g0_y1', money(y1, 2))}", "value": round(y1, 3), "color": T.ACCENT},
                {"label": "Committed yrs 2-3", "value": round(g0 - y1, 3), "color": T.GREY_700},
                {
                    "label": f"After pilot {self.fd('bc.g1_total', money(g1, 2))}",
                    "value": round(g1, 3),
                    "color": T.GREY_300,
                },
            ],
            total_label=f"3-year total {self.fd('bc.cost_total')} · headroom {self.fd('bc.headroom')}",
        )
        self._caption(
            add, box, step, "Wave 2-3 spend is released only at stage gates; contingency allocated pro rata.", 0.4
        )

    def _v_scenario_table(self, box, step, add, sd=None):
        s = self.bc["scenarios"]
        names = ("low", "base", "high")
        series = [
            {
                "name": "NPV incl. inventory cash",
                "values": [round(s[n]["npv_cash"], 1) for n in names],
                "colors": [T.GREY_500, T.ACCENT, T.GREY_500],
            },
            {
                "name": "NPV profit only",
                "values": [round(s[n]["npv_pl"], 1) for n in names],
                "colors": [T.GREY_300] * 3,
            },
            {
                "name": "Yr-3 profit run-rate",
                "values": [round(s[n]["runrate_y3"], 1) for n in names],
                "colors": [T.GREY_700] * 3,
            },
        ]
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": 2.6},
            step,
            "visual",
            type="clustered_column",
            categories=["Low", "Base", "High"],
            series=series,
            number_format='"$"0.0"M"',
            value_prefix="$",
            value_suffix="M",
            decimals=1,
            legend=True,
        )
        rows = [["", "Low", "Base", "High"]]
        rows.append(["3-yr investment"] + [money(s[n]["cost_total"], 2) for n in names])
        rows.append(["Inventory cash (one-off)"] + [money(s[n]["wc_total"]) for n in names])
        rows.append(
            ["Payback, profit only"]
            + [f"{s[n]['payback_pl_yrs']:.1f} yrs" if s[n].get("payback_pl_yrs") else ">3 yrs" for n in names]
        )
        rows.append(["Descoped to stay < cap"] + [", ".join(s[n].get("descoped", [])) or "-" for n in names])
        add(
            "table",
            {"x": box["x"], "y": box["y"] + 2.7, "w": box["w"], "h": 0.3 * len(rows)},
            step,
            "visual-table",
            rows=rows,
            col_w=[2.35, 1.2, 1.2, 1.2],
            size=9.5,
            hot_rows=[],
            hot_col=2,
        )
        self._caption(
            add,
            box,
            step,
            f"Profit-only NPV turns negative if benefits fall {self.fd('bc.switch_pl')} below base.",
            0.3,
        )

    _v_scenario_chart = _v_scenario_table

    def _v_tornado(self, box, step, add, sd=None):
        rows = self.bc["tornado"][:6]
        add(
            "chart",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"] - 0.35},
            step,
            "visual",
            type="clustered_bar",
            categories=[r["assumption"] for r in rows],
            series=[
                {"name": "Low value", "values": [round(r["npv_cash_low"], 2) for r in rows], "color": T.GREY_300},
                {"name": "High value", "values": [round(r["npv_cash_high"], 2) for r in rows], "color": T.ACCENT},
            ],
            overlap=100,
            number_format='"$"0.0"M"',
            value_prefix="$",
            value_suffix="M",
            decimals=1,
            legend=True,
        )
        self._caption(add, box, step, "Change in 3-yr NPV (incl. cash), $M", 0.3)

    @staticmethod
    def _roadmap_rows(hot: bool = True) -> list[dict[str, Any]]:
        return [
            {
                "label": "Pilot: fresh AI ordering + markdown, top-SKU replenishment, supplier scorecards",
                "start": 0,
                "end": 6,
                "hot": hot,
            },
            {
                "label": "Wave 1: forecasting & replenishment to all stores and DCs via ERP/POS interfaces",
                "start": 6,
                "end": 18,
                "hot": False,
            },
            {
                "label": "Wave 2: promotions & pricing analytics, supplier collaboration, assortment",
                "start": 18,
                "end": 36,
                "hot": False,
            },
        ]

    @staticmethod
    def _window_lanes(windows: list[dict[str, Any]], months: int, width_in: float) -> list[dict[str, Any]]:
        """Give each shaded window a label lane so labels never collide; adjacent windows share one label."""
        out: list[dict[str, Any]] = []
        for w in sorted(windows, key=lambda w: w["start"]):
            w = dict(w)
            if w.get("kind") == "prep":  # light shading only; the caption explains it
                w["text"], w["lane"] = "", 0
                out.append(w)
                continue
            prev = next((o for o in reversed(out) if o.get("text")), None)
            if prev and w["start"] - prev["_end"] <= 0.75:  # e.g. Ramadan + Eid: one label
                if w["label"] not in prev["text"]:
                    prev["text"] += " / " + w["label"]
                prev["_end"] = w["end"]
                w["text"], w["lane"] = "", 0
            else:
                w["text"], w["_end"] = w["label"], w["end"]
            out.append(w)
        lane_end = [-1.0, -1.0]
        for w in out:
            if not w["text"]:
                continue
            x = w["start"] / months * width_in
            tw = T.text_width_in(w["text"], 8, True) + 0.12
            lane = next((i for i, e in enumerate(lane_end) if x >= e), None)
            if lane is None:
                w["text"], w["lane"] = "", 0
                continue
            w["lane"] = lane
            lane_end[lane] = x + tw
        for w in out:
            w.pop("_end", None)
            w.setdefault("lane", 0)
        return out

    def _v_roadmap_table(self, box, step, add, sd=None):
        months = 36
        rows = self._roadmap_rows()
        el = self.bc.get("early_levers", [])
        marks = []
        if el:
            marks.append(
                {
                    "points": [lv["month"] for lv in el],
                    "text": "First benefits: " + " · ".join(f"{lv['id']} m{lv['month']}" for lv in el),
                    "hot": False,
                }
            )
        marks += [
            {"points": [6], "text": "G1 pilot readout releases wave 1", "hot": True},
            {"points": [18], "text": "G2 benefit tracking vs case", "hot": False},
        ]
        windows = self.x.seasonality.month_windows(months) if self.x.seasonality else []
        windows = self._window_lanes(windows, months, box["w"])
        gh = box["h"] - 0.5
        add(
            "gantt",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": gh},
            step,
            "visual",
            months=months,
            ticks=[0, 6, 12, 18, 24, 30, 36],
            rows=rows,
            marks=marks,
            windows=windows,
        )
        cap = "First measurable levers: " + ", ".join(f"{lev['id']} (month {lev['month']})" for lev in el)
        if windows:
            cap += ". Shaded: peak trading windows (light: preparation)."
        self._caption(add, box, step, cap, 0.45)

    _v_gantt = _v_roadmap_table

    def _v_traceability_table(self, box, step, add, sd=None):
        slides_for: dict[str, list[str]] = {}
        ev_for: dict[str, set] = {}
        for s in self.sd:
            for r in s.get("requirement_ids", []):
                slides_for.setdefault(r, []).append(s["id"])
                ev_for.setdefault(r, set()).update(s.get("evidence_ids", []))
        rows = [["Req", "Requirement", "Slides", "Evidence"]]
        missing = []
        for r in self.rfp.requirements:
            sl = slides_for.get(r.id)
            if not sl:
                missing.append(len(rows))
            rows.append(
                [
                    r.id,
                    r.text[:48] + ("…" if len(r.text) > 48 else ""),
                    ", ".join(sl or ["MISSING"]),
                    ", ".join(sorted(ev_for.get(r.id, set()))[:4]) or "RFP / model",
                ]
            )
        row_h = min(0.3, (box["h"] - 0.05) / max(len(rows), 1))
        add(
            "table",
            {"x": box["x"], "y": box["y"] - 0.05, "w": box["w"], "h": row_h * len(rows)},
            step,
            "visual",
            rows=rows,
            col_w=[0.55, 2.7, 2.25, 1.8],
            size=8 if len(rows) > 14 else 9,
            hot_rows=missing,
            hot_col=2,
        )

    def _v_compliance_summary(self, box, step, add, sd=None):
        c = self.x.compliance
        tiles = c.tiles()
        add("tiles", {"x": box["x"], "y": box["y"], "w": box["w"], "h": 0.9}, step, "visual", mode="tiles", tiles=tiles)
        rows = c.table_rows()
        rh = min(0.34, (box["h"] - 1.1) / max(len(rows), 1))
        add(
            "table",
            {"x": box["x"], "y": box["y"] + 1.05, "w": box["w"], "h": rh * len(rows)},
            step,
            "visual-table",
            rows=rows,
            col_w=[1.5, 2.25, 2.2],
            size=9,
            hot_rows=c.hot_rows(rows),
            hot_col=2,
        )

    def _v_seasonality_timeline(self, box, step, add, sd=None):
        """The programme phases (grey) with the peak trading windows shaded across them."""
        s = self.x.seasonality
        months = 36 if s.span_months() > 18 else max(12, s.span_months())
        every = 3 if months <= 18 else 6
        windows = self._window_lanes(s.month_windows(months), months, box["w"])
        add(
            "gantt",
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"] - 0.6},
            step,
            "visual",
            months=months,
            ticks=list(range(0, months + 1, every)),
            tick_labels=s.tick_labels(months, every),
            rows=[r for r in self._roadmap_rows(hot=False) if r["start"] < months],
            marks=[],
            windows=windows,
        )
        self._caption(
            add,
            box,
            step,
            f"Programme start {s.start_label()}. Shaded: peak trading windows (light: preparation). "
            + (s.caveat or "Dates as supplied by research facts."),
            0.58,
        )


def build_spec(
    slides: list[dict[str, Any]] | list[Slide],
    rfp: RFP,
    facts: dict[str, Fact],
    bc: dict[str, Any],
    kpis: list[KPIAssessment],
    ev: Any,
    extras: DeckExtras | None = None,
) -> DeckSpec:
    dicts = [s if isinstance(s, dict) else slide_dict(s, facts) for s in slides if isinstance(s, dict) or s.content]
    return SpecBuilder([dict(d) for d in dicts], rfp, facts, bc, kpis, ev, extras).build()
