"""Deck renderer: DeckSpec -> editable 16:9 .pptx (python-pptx), with native charts and click builds.

Layout is a code-defined grid (never model-placed), computed once in ``spec.py`` and shared with the
HTML deck. Every chart is a native, editable PowerPoint chart (right-click -> Edit Data works); diagrams
(process flow, Gantt, cap bar, tiles) are native shapes. Builds: each build step of the spec becomes one
click; the shapes of an element are grouped so a column, a chart or a diagram enters as one unit.

``DeckRenderer`` keeps the constructor the pipeline already calls and adds ``render_html``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from ..state import RFP, Fact, KPIAssessment, Slide
from . import theme as T
from .extras import DeckExtras
from .pptx_anim import apply_builds
from .spec import DeckSpec, Element, SlideSpec, build_spec

ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
ANCHOR = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}


def rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h.lstrip("#").upper())


def I(v: float) -> int:  # noqa: E743 - inches -> EMU
    return int(Inches(v))


def builds_enabled(default: bool = True) -> bool:
    v = os.environ.get("HORIZON_DECK_BUILDS")
    return default if v is None else v.strip().lower() not in ("0", "false", "off", "no")


# ----------------------------------------------------------------------------- primitives
def _text(
    shapes,
    x,
    y,
    w,
    h,
    text="",
    size=12,
    bold=False,
    color=T.INK,
    align="l",
    anchor="t",
    fill=None,
    line=None,
    italic=False,
):
    box = shapes.add_textbox(I(x), I(y), I(w), I(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = ANCHOR[anchor]
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    p = tf.paragraphs[0]
    p.alignment = ALIGN[align]
    r = p.add_run()
    r.text = text
    f = r.font
    f.size, f.bold, f.italic, f.name = Pt(size), bold, italic, T.FONT
    f.color.rgb = rgb(color)
    if fill:
        box.fill.solid()
        box.fill.fore_color.rgb = rgb(fill)
    if line:
        box.line.color.rgb = rgb(line)
        box.line.width = Pt(0.75)
    return box


def _shape(shapes, kind, x, y, w, h, fill, line=None, line_w=0.75):
    s = shapes.add_shape(kind, I(x), I(y), I(w), I(h))
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = rgb(line)
        s.line.width = Pt(line_w)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    return s


def _rect(shapes, x, y, w, h, fill, line=None):
    return _shape(shapes, MSO_SHAPE.RECTANGLE, x, y, w, h, fill, line)


def _para_text(shape, lines: list[tuple[str, float, bool, str]], align="c", anchor="m"):
    """Write [(text, size, bold, colour)] paragraphs into an autoshape."""
    tf = shape.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = ANCHOR[anchor]
    tf.margin_left = tf.margin_right = Inches(0.06)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    for i, (t, size, bold, col) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = ALIGN[align]
        r = p.add_run()
        r.text = t
        r.font.size, r.font.bold, r.font.name = Pt(size), bold, T.FONT
        r.font.color.rgb = rgb(col)


# ----------------------------------------------------------------------------- renderer
class PptxRenderer:
    def __init__(self, spec: DeckSpec, builds: bool | None = None):
        self.spec = spec
        self.builds = builds_enabled() if builds is None else builds
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = I(T.SLIDE_W), I(T.SLIDE_H)
        self.blank = self.prs.slide_layouts[6]
        self.build_map: dict[str, list[list[int]]] = {}  # slide id -> clicks -> shape ids (for tests / QA)

    def render(self, out: Path) -> Path:
        for s in self.spec.slides:
            self._slide(s)
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        self.prs.core_properties.title = self.spec.title[:250]
        self.prs.core_properties.subject = f"{self.spec.client} proposal"
        self.prs.save(out)
        return out

    def _slide(self, s: SlideSpec) -> None:
        sl = self.prs.slides.add_slide(self.blank)
        steps: dict[int, list[int]] = {}
        for e in s.elements:
            ids = self._element(sl, e)
            if e.step > 0:
                steps.setdefault(e.step, []).extend(ids)
        sl.notes_slide.notes_text_frame.text = s.notes
        clicks = [steps[k] for k in sorted(steps)]
        self.build_map[s.id] = clicks
        if self.builds:
            apply_builds(sl, clicks)

    def _element(self, sl, e: Element) -> list[int]:
        """Draw one element; returns the top-level shape ids to animate."""
        fn = getattr(self, f"_e_{e.kind}")
        if e.kind in ("table", "chart", "text", "rect"):
            shp = fn(sl.shapes, e)
            return [shp.shape_id]
        grp = sl.shapes.add_group_shape()
        grp.name = e.id
        fn(grp.shapes, e)
        return [grp.shape_id]

    # ------------------------------------------------------------------ simple elements
    def _e_text(self, shapes, e: Element):
        d, b = e.data, e.box
        s = _text(
            shapes,
            b.x,
            b.y,
            b.w,
            b.h,
            d.get("text", ""),
            d.get("size", 12),
            d.get("bold", False),
            d.get("color", T.INK),
            d.get("align", "l"),
            d.get("anchor", "t"),
            d.get("fill"),
            d.get("line"),
        )
        s.name = e.id
        return s

    def _e_rect(self, shapes, e: Element):
        b = e.box
        s = _rect(shapes, b.x, b.y, b.w, b.h, e.data.get("fill", T.GREY_100), e.data.get("line"))
        s.name = e.id
        return s

    def _e_bullets(self, shapes, e: Element):
        d, b = e.data, e.box
        size = d.get("size", 12)
        y = b.y
        if d.get("heading"):
            hh = d.get("head_h", 0.55)
            _text(shapes, b.x, b.y, b.w, hh - 0.13, d["heading"], d.get("heading_size", 13.5), True, T.NAVY, anchor="b")
            _rect(shapes, b.x + 0.05, b.y + hh - 0.12, 0.6, 0.03, T.ACCENT)
            y = b.y + hh
        box = shapes.add_textbox(I(b.x), I(y), I(b.w), I(b.bottom - y))
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.05)
        for i, t in enumerate(d.get("bullets", [])):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.space_after = Pt(6)
            r1 = p.add_run()
            r1.text = f"{d.get('marker', '■')}  "
            r1.font.size, r1.font.name = Pt(max(T.MIN_FONT_PT, size - 4)), T.FONT
            r1.font.color.rgb = rgb(d.get("marker_color", T.ACCENT))
            r2 = p.add_run()
            r2.text = t
            r2.font.size, r2.font.name = Pt(size), T.FONT
            r2.font.color.rgb = rgb(d.get("color", T.INK))

    def _e_table(self, shapes, e: Element):
        d, b = e.data, e.box
        rows = d["rows"]
        gf = shapes.add_table(len(rows), len(rows[0]), I(b.x), I(b.y), I(b.w), I(b.h))
        gf.name = e.id
        t = gf.table
        widths = d.get("col_w") or [b.w / len(rows[0])] * len(rows[0])
        scale = b.w / sum(widths)
        for j, cw in enumerate(widths):
            t.columns[j].width = I(cw * scale)
        rh = b.h / len(rows)
        hot_rows, hot_col = set(d.get("hot_rows", [])), d.get("hot_col")
        for i, row in enumerate(rows):
            t.rows[i].height = I(rh)
            for j, val in enumerate(row):
                cell = t.cell(i, j)
                cell.text = str(val)
                cell.margin_left = cell.margin_right = Inches(0.05)
                cell.margin_top = cell.margin_bottom = Inches(0.02)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                para = cell.text_frame.paragraphs[0]
                run = para.runs[0] if para.runs else para.add_run()
                run.font.size, run.font.name = Pt(d.get("size", 10)), T.FONT
                cell.fill.solid()
                if i == 0:
                    cell.fill.fore_color.rgb = rgb(T.NAVY)
                    run.font.bold, run.font.color.rgb = True, rgb(T.WHITE)
                else:
                    cell.fill.fore_color.rgb = rgb(T.WHITE if i % 2 else T.GREY_100)
                    run.font.color.rgb = rgb(T.INK)
                    if i in hot_rows and (hot_col is None or j == hot_col):
                        run.font.bold, run.font.color.rgb = True, rgb(T.ACCENT)
        return gf

    # ------------------------------------------------------------------ charts (native)
    def _e_chart(self, shapes, e: Element):
        d, b = e.data, e.box
        kind = d["type"]
        if kind == "waterfall":
            gf = self._waterfall(shapes, e)
        else:
            cd = CategoryChartData()
            cd.categories = d["categories"]
            for s in d["series"]:
                cd.add_series(s["name"], s["values"])
            ct = {
                "stacked_column": XL_CHART_TYPE.COLUMN_STACKED,
                "clustered_column": XL_CHART_TYPE.COLUMN_CLUSTERED,
                "clustered_bar": XL_CHART_TYPE.BAR_CLUSTERED,
                "range_bar": XL_CHART_TYPE.BAR_STACKED,
            }[kind]
            gf = shapes.add_chart(ct, I(b.x), I(b.y), I(b.w), I(b.h), cd)
            ch = gf.chart
            self._style(ch, d.get("legend", False))
            plot = ch.plots[0]
            plot.gap_width = 55 if kind == "range_bar" else 70
            if kind in ("stacked_column", "range_bar") or d.get("overlap"):
                plot.overlap = 100
            stacked = kind in ("stacked_column", "range_bar")
            for s_spec, ser in zip(d["series"], plot.series, strict=True):
                if s_spec.get("hidden"):
                    ser.format.fill.background()
                    ser.format.line.fill.background()
                    continue
                cols = s_spec.get("colors") or [s_spec.get("color", T.GREY_500)] * len(s_spec["values"])
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = rgb(cols[0])
                ser.invert_if_negative = False
                for i, c in enumerate(cols):
                    pt = ser.points[i]
                    pt.format.fill.solid()
                    pt.format.fill.fore_color.rgb = rgb(c)
                if kind == "range_bar":
                    continue
                dl = ser.data_labels
                dl.show_value = True
                dl.number_format = d.get("number_format", "General")
                dl.number_format_is_linked = False
                dl.font.size = Pt(9)
                # stacked charts only accept ctr / inEnd / inBase label positions (outEnd forces a repair)
                dl.position = XL_LABEL_POSITION.CENTER if stacked else XL_LABEL_POSITION.OUTSIDE_END
                for i, c in enumerate(cols):
                    lab = ser.points[i].data_label
                    lab.font.size = Pt(9)
                    lab.font.color.rgb = rgb(T.WHITE if stacked and T.luminance(c) < 0.3 else T.INK)
            if kind == "range_bar":
                self._range_labels(ch, d)
            va = ch.value_axis
            va.has_major_gridlines = kind == "range_bar"
            if va.has_major_gridlines:
                va.major_gridlines.format.line.color.rgb = rgb(T.GREY_200)
                va.major_unit = 25
            if d.get("axis_max") is not None:
                va.maximum_scale = d["axis_max"]
            if d.get("axis_min") is not None:
                va.minimum_scale = d["axis_min"]
            va.tick_labels.font.size = Pt(9)
            va.tick_labels.number_format = d.get("number_format", "General")
            va.tick_labels.number_format_is_linked = False
            va.format.line.fill.background()
            if kind in ("stacked_column", "clustered_column"):
                va.visible = False  # direct labels instead of an axis (declutter)
            ca = ch.category_axis
            ca.tick_labels.font.size = Pt(9)
            ca.format.line.color.rgb = rgb(T.GREY_300)
            if kind in ("range_bar", "clustered_bar"):
                ca.reverse_order = True  # first category on top, reading order
        gf.name = e.id
        return gf

    def _style(self, ch, legend: bool):
        ch.font.size = Pt(9)
        ch.font.name = T.FONT
        ch.font.color.rgb = rgb(T.GREY_900)
        ch.has_legend = legend
        if legend:
            ch.legend.position = XL_LEGEND_POSITION.BOTTOM
            ch.legend.include_in_layout = False
            ch.legend.font.size = Pt(9)

    def _range_labels(self, ch, d: dict[str, Any]) -> None:
        """Custom per-KPI labels ("92-94% · Unrealistic") placed where the spec found room."""
        base, rng, gap = ch.plots[0].series
        spec = d["series"][1]
        for i, text in enumerate(spec.get("labels") or []):
            where = (spec.get("label_pos") or ["gap"] * len(spec["labels"]))[i]
            ser, position, colour = {
                "gap": (gap, XL_LABEL_POSITION.INSIDE_BASE, T.INK),
                "base": (base, XL_LABEL_POSITION.INSIDE_END, T.INK),
                "range": (rng, XL_LABEL_POSITION.CENTER, T.WHITE),
            }[where]
            lab = ser.points[i].data_label
            lab.has_text_frame = True
            lab.text_frame.text = text
            lab.position = position
            run = lab.text_frame.paragraphs[0].runs[0]
            run.font.size = Pt(8.5)
            run.font.bold = True
            run.font.color.rgb = rgb(colour)

    def _waterfall(self, shapes, e: Element):
        """Stacked column with an invisible base series (python-pptx has no native waterfall type)."""
        d, b = e.data, e.box
        base, vis, run = [], [], 0.0
        if d.get("start") is not None:
            base.append(0)
            vis.append(d["start"])
            run = d["start"]
        for delta in d["steps"]:
            base.append(run if delta >= 0 else run + delta)
            vis.append(abs(delta))
            run += delta
        base.append(0)
        vis.append(d.get("total", run))
        cd = CategoryChartData()
        cd.categories = d["categories"]
        cd.add_series("base", base)
        cd.add_series("value", vis)
        gf = shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, I(b.x), I(b.y), I(b.w), I(b.h), cd)
        ch = gf.chart
        self._style(ch, False)
        plot = ch.plots[0]
        plot.gap_width = 55
        plot.overlap = 100
        s_base, s_val = plot.series
        s_base.format.fill.background()
        s_base.format.line.fill.background()
        cols = d.get("colors") or [T.GREY_500] * len(vis)
        s_val.format.fill.solid()
        s_val.format.fill.fore_color.rgb = rgb(cols[0])
        for i, c in enumerate(cols):
            pt = s_val.points[i]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = rgb(c)
        dl = s_val.data_labels
        dl.show_value = True
        dl.number_format = d.get("number_format", "General")
        dl.number_format_is_linked = False
        dl.font.size = Pt(10)
        dl.font.bold = True
        dl.position = XL_LABEL_POSITION.INSIDE_END
        signed = ([d["start"]] if d.get("start") is not None else []) + list(d["steps"]) + [vis[-1]]
        for i, c in enumerate(cols):
            lab = s_val.points[i].data_label
            colour = rgb(T.WHITE if T.luminance(c) < 0.3 else T.INK)
            if signed[i] < 0:  # the bar height is |delta|; say the sign explicitly
                lab.has_text_frame = True
                lab.text_frame.text = T.fmt_val(signed[i], d)
                lab.position = XL_LABEL_POSITION.INSIDE_END
                run = lab.text_frame.paragraphs[0].runs[0]
                run.font.size, run.font.bold, run.font.color.rgb = Pt(10), True, colour
                continue
            lab.font.size = Pt(10)
            lab.font.bold = True
            lab.font.color.rgb = colour
        va = ch.value_axis
        va.has_major_gridlines = False
        va.visible = False
        va.minimum_scale = 0
        ch.category_axis.tick_labels.font.size = Pt(9)
        ch.category_axis.format.line.color.rgb = rgb(T.GREY_300)
        return gf

    # ------------------------------------------------------------------ diagrams (native shapes)
    def _e_tiles(self, shapes, e: Element):
        d, b = e.data, e.box
        mode = d.get("mode", "tiles")
        tiles = d.get("tiles", [])
        if mode == "tracker":
            x = b.x
            for t in tiles:
                w = T.text_width_in(t["label"], 8, t["on"]) + 0.22
                _text(shapes, x, b.y, w, b.h, t["label"], 8, t["on"], T.NAVY if t["on"] else T.GREY_700, "c", "m")
                if t["on"]:
                    _rect(shapes, x + 0.06, b.y + b.h - 0.02, w - 0.12, 0.03, T.ACCENT)
                x += w + 0.04
            return
        if mode == "list":
            y = b.y
            for t in tiles:
                _text(shapes, b.x, y, 1.95, 0.48, t["label"], 10.5, False, d.get("color", T.WHITE))
                _text(shapes, b.x + 1.9, y, b.w - 1.9, 0.48, t["value"], 10.5, True, d.get("color", T.WHITE), "r")
                y += 0.52
            return
        n = max(len(tiles), 1)
        gap = 0.15
        w = (b.w - gap * (n - 1)) / n
        for i, t in enumerate(tiles):
            x = b.x + i * (w + gap)
            _rect(shapes, x, b.y, w, b.h, T.GREY_100)
            _rect(shapes, x, b.y, w, 0.05, T.ACCENT if t.get("hot") else T.GREY_300)
            vs = T.tile_value_size(t["value"], w)
            _text(
                shapes,
                x + 0.1,
                b.y + 0.08,
                w - 0.2,
                0.48,
                t["value"],
                vs,
                True,
                T.ACCENT if t.get("hot") else T.NAVY,
                anchor="m",
            )
            _text(shapes, x + 0.1, b.y + 0.55, w - 0.2, b.h - 0.58, t["label"], 9, False, T.GREY_700)

    def _e_flow(self, shapes, e: Element):
        d, b = e.data, e.box
        sw = d["stage_w"]
        sh = T.FLOW_STAGE_H
        for i, st in enumerate(d["stages"]):
            x = b.x + st["x"]
            hot = st.get("hot")
            s = _shape(
                shapes,
                MSO_SHAPE.ROUNDED_RECTANGLE,
                x,
                b.y,
                sw,
                sh,
                T.ACCENT_SOFT if hot else T.GREY_100,
                T.ACCENT if hot else T.GREY_300,
                1.25 if hot else 0.75,
            )
            s.adjustments[0] = 0.12
            _para_text(
                s, [(st["label"], 12.5, True, T.ACCENT if hot else T.NAVY), (st.get("sub", ""), 9, False, T.GREY_700)]
            )
            if i < len(d["stages"]) - 1:
                _shape(
                    shapes,
                    MSO_SHAPE.RIGHT_ARROW,
                    x + sw + 0.1,
                    b.y + sh / 2 - 0.13,
                    T.FLOW_ARROW - 0.2,
                    0.26,
                    T.GREY_300,
                )
        py = b.y + sh + 0.16
        ph = b.h - sh - 0.16 - 0.2
        for pn in d["pains"]:
            x = b.x + pn["x"]
            hot = pn.get("hot")
            _rect(shapes, x + T.FLOW_PAIN_W / 2 - 0.01, b.y + sh, 0.02, 0.16, T.ACCENT if hot else T.GREY_300)
            s = _shape(shapes, MSO_SHAPE.RECTANGLE, x, py, T.FLOW_PAIN_W, ph, T.WHITE, T.ACCENT if hot else T.GREY_300)
            _para_text(
                s,
                [
                    (pn["kind"].upper(), 8, True, T.ACCENT if hot else T.GREY_700),
                    (pn["value"], 13, True, T.ACCENT if hot else T.NAVY),
                    (pn["label"], 8.5, False, T.GREY_700),
                ],
            )
        _text(shapes, b.x, b.bottom - 0.2, b.w, 0.2, d.get("caption", ""), 8, False, T.GREY_700, "r")

    def _gantt_geom(self, e: Element):
        d, b = e.data, e.box
        months = d["months"]
        axis_h = 0.3
        n_bars, n_marks = len(d["rows"]), len(d.get("marks", []))
        lanes = 1 + max((w.get("lane", 0) for w in d.get("windows", [])), default=-1)
        win_h = 0.22 * lanes
        avail = b.h - axis_h - win_h
        unit = avail / max(n_bars * 2.0 + n_marks * 1.0, 1)
        bar_pitch, mark_pitch = min(unit * 2.0, 0.8), min(unit, 0.42)
        mx = lambda m: b.x + m / months * b.w
        return months, axis_h, bar_pitch, mark_pitch, mx, win_h

    def _e_gantt(self, shapes, e: Element):
        d, b = e.data, e.box
        _, axis_h, bar_pitch, mark_pitch, mx, _ = self._gantt_geom(e)
        rows_h = len(d["rows"]) * bar_pitch + len(d.get("marks", [])) * mark_pitch
        for w in d.get("windows", []):
            _rect(
                shapes,
                mx(w["start"]),
                b.y + axis_h,
                max(mx(w["end"]) - mx(w["start"]), 0.03),
                rows_h,
                T.GREY_100 if w.get("kind") == "prep" else T.ACCENT_SOFT,
            )
        # axis
        labels = d.get("tick_labels") or [f"M{t}" for t in d["ticks"]]
        for t, lab in zip(d["ticks"], labels, strict=False):
            _text(shapes, mx(t) - 0.35, b.y, 0.7, 0.24, lab, 8.5, False, T.GREY_700, "c")
            _rect(shapes, mx(t) - 0.004, b.y + axis_h - 0.04, 0.008, rows_h + 0.04, T.GREY_200)
        y = b.y + axis_h
        for r in d["rows"]:
            hot = r.get("hot")
            _text(shapes, b.x, y + 0.02, b.w, 0.3, r["label"], 9, hot, T.ACCENT if hot else T.INK)
            _rect(
                shapes,
                mx(r["start"]) + 0.02,
                y + 0.34,
                max(mx(r["end"]) - mx(r["start"]) - 0.04, 0.05),
                min(0.26, bar_pitch - 0.4),
                T.ACCENT if hot else T.GREY_500,
            )
            y += bar_pitch
        for m in d.get("marks", []):
            hot = m.get("hot")
            col = T.ACCENT if hot else T.NAVY
            for pt in m["points"]:
                _shape(shapes, MSO_SHAPE.DIAMOND, mx(pt) - 0.09, y + mark_pitch / 2 - 0.09, 0.18, 0.18, col)
            last = mx(max(m["points"]))
            tw = T.text_width_in(m["text"], 9, hot) + 0.2
            tx = last + 0.14 if last + 0.14 + tw <= b.right else mx(min(m["points"])) - 0.14 - tw
            _text(shapes, tx, y, tw, mark_pitch, m["text"], 9, hot, col, anchor="m")
            y += mark_pitch
        for w in d.get("windows", []):
            text = w.get("text", w["label"])
            if text:
                tw = T.text_width_in(text, 8, True) + 0.12
                _text(shapes, mx(w["start"]), y + 0.02 + 0.22 * w.get("lane", 0), tw, 0.2, text, 8, True, T.ACCENT)

    def _e_capbar(self, shapes, e: Element):
        d, b = e.data, e.box
        cap = d["cap"] or sum(s["value"] for s in d["segments"]) or 1.0
        total = sum(s["value"] for s in d["segments"])
        scale = b.w * 0.92 / max(cap, total)
        y = b.y + 0.26
        cx = b.x + cap * scale
        _text(shapes, b.x, b.y, max(cx - 1.45 - b.x, 1.0), 0.24, d.get("total_label", ""), 9, True, T.NAVY)
        _rect(shapes, b.x, y, cap * scale, 0.26, T.GREY_100)
        x = b.x
        for s in d["segments"]:
            w = s["value"] * scale
            if w > 0:
                _rect(shapes, x, y, w, 0.26, s["color"])
            x += w
        _rect(shapes, cx - 0.015, y - 0.08, 0.03, 0.42, T.NAVY)
        _text(shapes, cx - 1.35, y - 0.3, 1.4, 0.22, d.get("cap_label", ""), 8.5, True, T.NAVY, "r")
        lx = b.x
        ly = y + 0.32
        for s in d["segments"]:
            _rect(shapes, lx, ly + 0.06, 0.12, 0.12, s["color"])
            tw = T.text_width_in(s["label"], 8.5) + 0.15
            _text(shapes, lx + 0.14, ly, tw, 0.24, s["label"], 8.5, False, T.INK)
            lx += 0.14 + tw + 0.15


class DeckRenderer:
    """Pipeline-facing facade: same constructor as before, now producing PPTX and HTML from one spec."""

    def __init__(
        self,
        rfp: RFP,
        facts: dict[str, Fact],
        bc: dict[str, Any],
        kpis: list[KPIAssessment],
        ev: Any,
        slides: list[Slide] | list[dict[str, Any]],
        extras: DeckExtras | None = None,
        builds: bool | None = None,
    ):
        self.spec = build_spec(slides, rfp, facts, bc, kpis, ev, extras)
        self.builds = builds

    def render(self, out: Path) -> Path:
        return PptxRenderer(self.spec, self.builds).render(out)

    def render_html(self, out: Path) -> Path:
        from .html_renderer import render_html

        return render_html(self.spec, out)

    def write_qa(self, out_dir: Path, pptx: Path, html: Path | None = None) -> dict[str, Any] | None:
        """Code QA (always) and browser checks + PNGs (HORIZON_DECK_SCREENSHOTS=1) -> deck_qa.json. Never raises."""
        import json

        from .qa import run_qa

        try:
            shots = os.environ.get("HORIZON_DECK_SCREENSHOTS", "0").lower() in ("1", "true", "yes", "on")
            rep = run_qa(self.spec, pptx, html, png_dir=(Path(out_dir) / "deck_png") if shots else None)
            (Path(out_dir) / "deck_qa.json").write_text(json.dumps(rep, indent=1))
            return rep
        except Exception as e:  # QA must not break the run's finalize step
            print(f"[finalize] deck QA skipped: {e}")
            return None
