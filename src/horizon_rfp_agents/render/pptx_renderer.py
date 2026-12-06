"""Deck renderer: slide JSON + facts -> editable 16:9 .pptx (python-pptx).

Layout is a code-defined grid (never model-placed): title band, two columns, takeaway band, source
footnote. Charts and tables are built by code from the business case / realism / evidence - an LLM
never draws a chart or types a number into one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from ..evidence import EvidencePack
from ..facts import money, render_text
from ..state import RFP, Fact, KPIAssessment, Slide

NAVY = RGBColor(0x14, 0x21, 0x3D)
RUST = RGBColor(0xB5, 0x46, 0x2A)
INK = RGBColor(0x26, 0x2B, 0x33)
GREY = RGBColor(0x6B, 0x72, 0x80)
LIGHT = RGBColor(0xF1, 0xF3, 0xF6)
GREEN = RGBColor(0x2E, 0x7D, 0x4F)
AMBER = RGBColor(0xC7, 0x8A, 0x00)
RED = RGBColor(0xB0, 0x2A, 0x2A)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
VERDICT_COLOUR = {"Realistic": GREEN, "Stretch": AMBER, "Unrealistic": RED}

W, H = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.5)
COL_W = Inches(5.95)
GUTTER = Inches(0.43)
TOP = Inches(1.45)
COL_H = Inches(4.55)


def _tb(
    slide,
    x,
    y,
    w,
    h,
    text="",
    size=12,
    bold=False,
    color=INK,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    font="Calibri",
):
    box = slide.shapes.add_textbox(x, y, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = text
    r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(size), bold, color, font
    return box


def _rect(slide, x, y, w, h, fill, line=None):
    s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
    s.shadow.inherit = False
    return s


def _bullets(slide, x, y, w, h, heading, bullets, size=12):
    _tb(slide, x, y, w, Inches(0.4), heading, size=13.5, bold=True, color=RUST)
    _rect(slide, x, y + Inches(0.42), Inches(0.6), Emu(22000), RUST)
    box = slide.shapes.add_textbox(x, y + Inches(0.55), w, h - Inches(0.55))
    tf = box.text_frame
    tf.word_wrap = True
    for i, b in enumerate(bullets):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(7)
        r1 = p.add_run()
        r1.text = "■  "
        r1.font.size, r1.font.color.rgb = Pt(size - 4), RUST
        r2 = p.add_run()
        r2.text = b
        r2.font.size, r2.font.color.rgb, r2.font.name = Pt(size), INK, "Calibri"


def _table(
    slide, x, y, w, rows: list[list[str]], col_w: list[float], colour_col: int | None = None, size=10.5, row_h=0.36
):
    shape = slide.shapes.add_table(len(rows), len(rows[0]), x, y, w, Inches(row_h * len(rows)))
    t = shape.table
    for j, cw in enumerate(col_w):
        t.columns[j].width = Inches(cw)
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            cell = t.cell(i, j)
            cell.text = str(val)
            cell.margin_left = cell.margin_right = Inches(0.05)
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            para = cell.text_frame.paragraphs[0]
            run = para.runs[0] if para.runs else para.add_run()
            run.font.size = Pt(size)
            run.font.name = "Calibri"
            if i == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = NAVY
                run.font.bold, run.font.color.rgb = True, WHITE
            else:
                cell.fill.solid()
                cell.fill.fore_color.rgb = WHITE if i % 2 else LIGHT
                run.font.color.rgb = INK
                if colour_col is not None and j == colour_col and val in VERDICT_COLOUR:
                    run.font.bold, run.font.color.rgb = True, VERDICT_COLOUR[val]
    return shape


def _style_chart(chart, legend=True):
    chart.font.size = Pt(10)
    chart.font.name = "Calibri"
    chart.has_legend = legend
    if legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False


def _waterfall(
    slide, x, y, w, h, labels, deltas, start_label=None, start=None, end_label=None, colours=None, fmt='"$"#,##0.0"M"'
):
    """Stacked column with an invisible base series (python-pptx has no native waterfall)."""
    base, vis, run = [], [], 0.0
    cats = []
    if start is not None:
        cats.append(start_label)
        base.append(0)
        vis.append(start)
        run = start
    for lab, d in zip(labels, deltas, strict=True):
        cats.append(lab)
        base.append(run if d >= 0 else run + d)
        vis.append(abs(d))
        run += d
    if end_label:
        cats.append(end_label)
        base.append(0)
        vis.append(run)
    cd = CategoryChartData()
    cd.categories = cats
    cd.add_series("base", base)
    cd.add_series("value", vis)
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, x, y, w, h, cd)
    ch = gf.chart
    _style_chart(ch, legend=False)
    plot = ch.plots[0]
    plot.gap_width = 60
    plot.overlap = 100
    s_base, s_val = plot.series[0], plot.series[1]
    s_base.format.fill.background()
    s_base.format.line.fill.background()
    s_val.format.fill.solid()
    s_val.format.fill.fore_color.rgb = NAVY
    for i in range(len(cats)):
        pt = s_val.points[i]
        pt.format.fill.solid()
        pt.format.fill.fore_color.rgb = colours[i] if colours else NAVY
    s_val.data_labels.show_value = True
    s_val.data_labels.number_format = fmt
    s_val.data_labels.number_format_is_linked = False
    s_val.data_labels.font.size = Pt(10)
    s_val.data_labels.position = XL_LABEL_POSITION.INSIDE_END
    ch.value_axis.has_major_gridlines = False
    ch.value_axis.tick_labels.font.size = Pt(9)
    ch.category_axis.tick_labels.font.size = Pt(9)
    return gf


class DeckRenderer:
    def __init__(
        self,
        rfp: RFP,
        facts: dict[str, Fact],
        bc: dict[str, Any],
        kpis: list[KPIAssessment],
        ev: EvidencePack,
        slides: list[Slide],
    ):
        self.rfp, self.f, self.bc, self.kpis, self.ev, self.slides = rfp, facts, bc, kpis, ev, slides
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = W, H
        self.blank = self.prs.slide_layouts[6]

    def r(self, t: str) -> str:
        return render_text(t, self.f)[0]

    # ------------------------------------------------------------------ chrome
    def _frame(self, s: Slide, idx: int, total: int):
        sl = self.prs.slides.add_slide(self.blank)
        c = s.content
        _rect(sl, 0, 0, W, Inches(0.12), NAVY)
        _tb(
            sl,
            MARGIN,
            Inches(0.3),
            W - 2 * MARGIN,
            Inches(1.0),
            self.r(c.title),
            size=22,
            bold=True,
            color=NAVY,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        _tb(
            sl,
            W - Inches(2.3),
            Inches(0.14),
            Inches(1.8),
            Inches(0.25),
            f"{self.rfp.client} | {s.id}",
            size=8,
            color=GREY,
            align=PP_ALIGN.RIGHT,
        )
        # takeaway band
        _rect(sl, MARGIN, Inches(6.12), W - 2 * MARGIN, Inches(0.5), NAVY)
        _tb(
            sl,
            MARGIN + Inches(0.15),
            Inches(6.12),
            W - 2 * MARGIN - Inches(0.3),
            Inches(0.5),
            "So what:  " + self.r(c.takeaway),
            size=12,
            bold=True,
            color=WHITE,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        # footnote: sources + assumption flags
        srcs = []
        for e in c.evidence_ids:
            ev = self.ev.get(e)
            if ev:
                srcs.append(f"{e} {ev.short_cite()}")
        foot = ("Sources: " + "; ".join(srcs)) if srcs else "Sources: client RFP; business-case model"
        if c.assumption_flags:
            foot += "   |   ⚠ Assumptions / data gaps: " + "; ".join(self.r(a) for a in c.assumption_flags)
        _tb(sl, MARGIN, Inches(6.68), W - 2 * MARGIN - Inches(0.6), Inches(0.6), foot, size=8, color=GREY)
        _tb(
            sl,
            W - Inches(0.9),
            Inches(7.05),
            Inches(0.5),
            Inches(0.3),
            f"{idx}/{total}",
            size=8,
            color=GREY,
            align=PP_ALIGN.RIGHT,
        )
        sl.notes_slide.notes_text_frame.text = (
            self.r(c.speaker_notes)
            + "\n\nRequirements: "
            + ", ".join(s.plan.requirement_ids)
            + "\nMust prove: "
            + self.r(s.plan.must_prove)
        )
        return sl

    def _title_slide(self, s: Slide, total: int):
        sl = self.prs.slides.add_slide(self.blank)
        c = s.content
        _rect(sl, 0, 0, W, H, NAVY)
        _rect(sl, MARGIN, Inches(1.2), Inches(0.9), Emu(50000), RUST)
        _tb(sl, MARGIN, Inches(1.4), Inches(8.2), Inches(2.0), self.r(c.title), size=34, bold=True, color=WHITE)
        _tb(
            sl,
            MARGIN,
            Inches(3.5),
            Inches(8.2),
            Inches(0.5),
            self.r(c.right.heading),
            size=16,
            color=RGBColor(0xF0, 0xA0, 0x70),
        )
        box = sl.shapes.add_textbox(MARGIN, Inches(4.1), Inches(7.9), Inches(2.2))
        tf = box.text_frame
        tf.word_wrap = True
        for i, b in enumerate(c.right.bullets):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.space_after = Pt(6)
            run = p.add_run()
            run.text = "—  " + self.r(b)
            run.font.size, run.font.color.rgb = Pt(14), WHITE
        # right panel: KPI ask at a glance
        _rect(sl, Inches(8.9), Inches(1.2), Inches(3.9), Inches(5.0), RGBColor(0x1E, 0x2E, 0x52))
        _tb(
            sl,
            Inches(9.1),
            Inches(1.35),
            Inches(3.5),
            Inches(0.4),
            "What the client asked for",
            size=13,
            bold=True,
            color=RGBColor(0xF0, 0xA0, 0x70),
        )
        y = Inches(1.85)
        for k in self.rfp.kpis:
            val = f"{k.today:g} → {k.target:g}{'' if k.unit == '$M' else k.unit}"
            if k.unit == "$M":
                val = f"${k.today:g}M → ${k.target:g}M"
            _tb(sl, Inches(9.1), y, Inches(2.0), Inches(0.5), k.name, size=10.5, color=WHITE)
            _tb(
                sl,
                Inches(11.0),
                y,
                Inches(1.7),
                Inches(0.5),
                val,
                size=10.5,
                bold=True,
                color=WHITE,
                align=PP_ALIGN.RIGHT,
            )
            y += Inches(0.52)
        _tb(sl, MARGIN, Inches(6.7), Inches(9), Inches(0.4), self.r(c.takeaway), size=12, color=WHITE)
        _tb(
            sl,
            MARGIN,
            Inches(7.05),
            Inches(12),
            Inches(0.3),
            f"Generated by a 3-agent system (Research - Strategy - QA). Every number traces to the evidence pack, "
            f"the client RFP or the business-case model. RFP version {self.rfp.version}.",
            size=8,
            color=RGBColor(0xB8, 0xC0, 0xCC),
        )
        sl.notes_slide.notes_text_frame.text = self.r(c.speaker_notes)

    # ------------------------------------------------------------------ charts
    def _chart(self, sl, chart_id: str, x, y, w, h):
        fn = getattr(self, f"_c_{chart_id}", None)
        if fn is None:
            _tb(sl, x, y, w, Inches(0.5), f"[chart '{chart_id}' unavailable]", size=11, color=GREY)
            return
        fn(sl, x, y, w, h)

    def _c_kpi_realism_table(self, sl, x, y, w, h):
        rows = [["KPI", "Today", "Target", "Evidence range (yr 3)", "Verdict"]]
        for k in self.kpis:
            u = k.unit
            fmt = (lambda v: f"${v:g}M") if u == "$M" else (lambda v: f"{v:g}%")
            lo, hi = sorted([k.realistic_low, k.realistic_high])
            rows.append([k.name, fmt(k.today), fmt(k.target), f"{fmt(lo)}–{fmt(hi)}", k.verdict])
        _table(sl, x, y + Inches(0.1), w, rows, [1.9, 0.85, 0.85, 1.45, 0.9], colour_col=4, size=10.5, row_h=0.42)
        _tb(
            sl,
            x,
            y + Inches(0.15 + 0.42 * 9),
            w,
            Inches(0.5),
            "Verdict computed in code: required change vs evidence-backed achievable change "
            "(≤1.0× Realistic, <1.5× Stretch, ≥1.5× Unrealistic).",
            size=8.5,
            color=GREY,
        )

    BENCHMARKS: ClassVar[list] = [  # (metric, horizon value fn, [evidence ids])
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
        ("Inventory cover, days at cost", lambda s: s.f["br.inv_days"].display, ["DB-08", "DB-09"]),
        ("Supplier on-time delivery", lambda s: f"{s.rfp.kpis[7].today:g}%", ["DB-60"]),
        ("Gross margin", lambda s: f"{s.rfp.kpis[1].today:g}%", ["DB-03", "DB-78"]),
    ]

    def _c_benchmark_table(self, sl, x, y, w, h):
        from ..facts import ev_display

        rows = [["Metric", "Horizon", "Benchmark", "Source"]]
        for label, hv, ids in self.BENCHMARKS:
            evs = [self.ev.get(i) for i in ids if self.ev.get(i)]
            if not evs:
                rows.append([label, hv(self), "data gap", "-"])
                continue
            rows.append(
                [
                    label,
                    hv(self),
                    " / ".join(ev_display(e) for e in evs),
                    "; ".join(f"{e.id} {e.publisher.split('(')[0].strip()[:22]} {e.year}" for e in evs),
                ]
            )
        _table(sl, x, y + Inches(0.1), w, rows, [1.85, 0.85, 1.25, 2.0], size=9.5, row_h=0.52)
        _tb(
            sl,
            x,
            y + Inches(0.2 + 0.52 * len(rows)),
            w,
            Inches(0.5),
            "OSA benchmark: ECR average / 'Shelf Leaders' average (self-reported). Peer inventory days: Kroger / "
            "Albertsons. Supplier figure is a 2017 US estimate (reliability C).",
            size=8.5,
            color=GREY,
        )

    def _c_revenue_bridge(self, sl, x, y, w, h):
        b = self.bc["bridges"]["revenue"]
        _waterfall(
            sl,
            x,
            y,
            w,
            h - Inches(0.3),
            ["Market growth (no credit)", "Lost-sales recovery"],
            [b["market_growth_deadweight"], b["lost_sales_recovered"]],
            "Today",
            b["start"],
            "Year 3 (base)",
            colours=[NAVY, GREY, RUST, NAVY],
            fmt='"$"#,##0"M"',
        )
        _tb(
            sl,
            x,
            y + h - Inches(0.3),
            w,
            Inches(0.3),
            f"Target {money(b['target'], 0)}: gap {money(b['gap'], 0)} remains after programme + market.",
            size=9,
            color=GREY,
        )

    def _c_benefit_waterfall(self, sl, x, y, w, h):
        b = self.bc["scenarios"]["base"]["lever_flows"]
        labels = ["Waste reduction", "Lost-sales margin", "Holding cost"]
        vals = [b["L1"][-1], b["L2"][-1], b["L3H"][-1]]
        _waterfall(
            sl,
            x,
            y,
            w,
            h - Inches(0.45),
            labels,
            vals,
            None,
            None,
            "Yr-3 profit run-rate",
            colours=[RUST, RUST, RUST, NAVY],
        )
        _tb(
            sl,
            x,
            y + h - Inches(0.45),
            w,
            Inches(0.45),
            f"Plus one-off inventory cash release of {self.f['lv.L3.total'].display} (not profit; counted once). "
            "Forecast accuracy, OSA and supplier OTIF are enablers valued at $0 to avoid double counting.",
            size=9,
            color=GREY,
        )

    def _c_investment_profile(self, sl, x, y, w, h):
        lines = self.bc["scenarios"]["base"]["cost_lines"]
        cats = {
            "saas": "Software (SaaS)",
            "si": "Integration",
            "data": "Data",
            "app": "Apps",
            "change": "Change & PMO",
            "internal_fte": "Internal team",
            "cloud_llm": "Cloud / ML",
            "contingency": "Contingency",
        }
        agg: dict[str, list[float]] = {}
        for line in lines:
            k = cats.get(line["category"], line["category"])
            agg.setdefault(k, [0.0, 0.0, 0.0])
            for i in range(3):
                agg[k][i] += line["by_year"][i]
        cd = CategoryChartData()
        cd.categories = ["Year 1", "Year 2", "Year 3"]
        for k, v in agg.items():
            cd.add_series(k, [round(t, 2) for t in v])
        gf = sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, x, y, w, h - Inches(0.4), cd)
        ch = gf.chart
        _style_chart(ch)
        ch.plots[0].gap_width = 70
        palette = [
            NAVY,
            RUST,
            RGBColor(0x4A, 0x6F, 0xA5),
            RGBColor(0x8C, 0x9B, 0xB5),
            AMBER,
            GREY,
            RGBColor(0x2E, 0x7D, 0x4F),
            RGBColor(0xD9, 0xA4, 0x8F),
        ]
        for i, s in enumerate(ch.plots[0].series):
            s.format.fill.solid()
            s.format.fill.fore_color.rgb = palette[i % len(palette)]
        ch.value_axis.tick_labels.number_format = '"$"0.0"M"'
        ch.value_axis.tick_labels.number_format_is_linked = False
        ch.value_axis.has_major_gridlines = False
        _tb(
            sl,
            x,
            y + h - Inches(0.4),
            w,
            Inches(0.4),
            f"3-year total {self.f['bc.cost_total'].display} vs cap {self.f['c.budget_cap'].display} "
            f"(headroom {self.f['bc.headroom'].display}). Wave 2-3 spend released only at stage gates.",
            size=9,
            color=GREY,
        )

    def _c_scenario_table(self, sl, x, y, w, h):
        s = self.bc["scenarios"]
        rows = [["", "Low", "Base", "High"]]
        f2 = lambda v: money(v, 2)
        rows.append(["3-yr investment"] + [f2(s[n]["cost_total"]) for n in ("low", "base", "high")])
        rows.append(["Yr-3 profit run-rate"] + [money(s[n]["runrate_y3"]) for n in ("low", "base", "high")])
        rows.append(["Inventory cash (one-off)"] + [money(s[n]["wc_total"]) for n in ("low", "base", "high")])
        rows.append(["NPV incl. cash (8%)"] + [money(s[n]["npv_cash"]) for n in ("low", "base", "high")])
        rows.append(["NPV profit only (8%)"] + [money(s[n]["npv_pl"]) for n in ("low", "base", "high")])
        rows.append(
            ["Payback, profit only"]
            + [
                f"{s[n]['payback_pl_yrs']:.1f} yrs" if s[n]["payback_pl_yrs"] else ">3 yrs"
                for n in ("low", "base", "high")
            ]
        )
        rows.append(["Descoped to stay < cap"] + [", ".join(s[n]["descoped"]) or "-" for n in ("low", "base", "high")])
        _table(sl, x, y + Inches(0.1), w, rows, [2.35, 1.2, 1.2, 1.2], size=10.5, row_h=0.42)
        _tb(
            sl,
            x,
            y + Inches(0.2 + 0.42 * len(rows)),
            w,
            Inches(0.6),
            f"Profit-only NPV turns negative if benefits fall {self.f['bc.switch_pl'].display} below base. "
            "Computed in code; working capital excluded from profit.",
            size=9,
            color=GREY,
        )

    def _c_tornado(self, sl, x, y, w, h):
        rows = self.bc["tornado"][:5]
        cd = CategoryChartData()
        cd.categories = [r["assumption"] for r in rows]
        cd.add_series("Low value", [r["npv_cash_low"] for r in rows])
        cd.add_series("High value", [r["npv_cash_high"] for r in rows])
        gf = sl.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, x, y, w, h - Inches(0.3), cd)
        ch = gf.chart
        _style_chart(ch)
        ch.plots[0].overlap = 100
        for s, col in zip(ch.plots[0].series, [RUST, NAVY], strict=False):
            s.format.fill.solid()
            s.format.fill.fore_color.rgb = col
        _tb(sl, x, y + h - Inches(0.3), w, Inches(0.3), "Change in 3-yr NPV (incl. cash), $M", size=9, color=GREY)

    def _c_roadmap_table(self, sl, x, y, w, h):
        el = self.bc["early_levers"]
        rows = [
            ["Phase", "Scope", "Gate / funding"],
            [
                "0–6 months: Pilot",
                "Fresh AI ordering + markdown in pilot stores vs matched controls; "
                "top-SKU replenishment parameters; supplier scorecards (top suppliers)",
                "G1: measured waste & availability uplift (DiD) releases wave 1",
            ],
            [
                "6–18 months: Wave 1",
                "Roll out forecasting & replenishment to all stores and DCs; "
                "integrate via interfaces to existing ERP/POS",
                "G2: benefit tracking vs business case",
            ],
            [
                "18–36 months: Wave 2",
                "Promotions & pricing analytics, supplier collaboration, assortment; continuous model governance",
                "Run-rate benefits; model monitoring",
            ],
        ]
        _table(sl, x, y + Inches(0.1), w, rows, [1.45, 2.95, 1.55], size=9.5, row_h=0.95)
        _tb(
            sl,
            x,
            y + Inches(4.0),
            w,
            Inches(0.4),
            "First measurable levers: " + ", ".join(f"{lev['id']} (month {lev['month']})" for lev in el),
            size=9,
            color=GREY,
        )

    def _c_traceability_table(self, sl, x, y, w, h):
        slides_for: dict[str, list[str]] = {}
        ev_for: dict[str, set] = {}
        for s in self.slides:
            for r in s.plan.requirement_ids:
                slides_for.setdefault(r, []).append(s.id)
                if s.content:
                    ev_for.setdefault(r, set()).update(s.content.evidence_ids)
        rows = [["Req", "Requirement", "Slides", "Evidence"]]
        for r in self.rfp.requirements:
            rows.append(
                [
                    r.id,
                    r.text[:48] + ("…" if len(r.text) > 48 else ""),
                    ", ".join(slides_for.get(r.id, ["MISSING"])),
                    ", ".join(sorted(ev_for.get(r.id, set()))[:4]) or "RFP / model",
                ]
            )
        _table(sl, x, y, w, rows, [0.55, 2.85, 1.25, 1.3], size=7, row_h=0.205)

    # ------------------------------------------------------------------ main
    def render(self, out: Path) -> Path:
        total = len(self.slides)
        for idx, s in enumerate(self.slides, 1):
            if not s.content:
                continue
            if s.plan.layout == "title":
                self._title_slide(s, total)
                continue
            sl = self._frame(s, idx, total)
            lx, rx = MARGIN, MARGIN + COL_W + GUTTER
            c = s.content
            if s.plan.layout in ("chart_left", "table_left") and s.plan.chart:
                if s.plan.chart == "traceability_table":
                    self._chart(sl, s.plan.chart, lx, TOP - Inches(0.05), Inches(7.3), COL_H)
                    _bullets(
                        sl,
                        MARGIN + Inches(7.5),
                        TOP,
                        Inches(4.8),
                        COL_H,
                        self.r(c.right.heading),
                        [self.r(b) for b in c.right.bullets],
                        size=11,
                    )
                    continue
                self._chart(sl, s.plan.chart, lx, TOP, COL_W, COL_H)
            elif c.left:
                _bullets(sl, lx, TOP, COL_W, COL_H, self.r(c.left.heading), [self.r(b) for b in c.left.bullets])
            _bullets(sl, rx, TOP, COL_W, COL_H, self.r(c.right.heading), [self.r(b) for b in c.right.bullets])
            _rect(sl, MARGIN + COL_W + GUTTER / 2, TOP, Emu(9000), COL_H - Inches(0.1), RGBColor(0xD5, 0xD9, 0xE0))
        out.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(out)
        return out
