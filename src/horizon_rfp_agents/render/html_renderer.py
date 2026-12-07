"""DeckSpec -> ``deck.html``: one self-contained, animated, presentable HTML file (no CDN, no images; the Geist font is embedded).

Why a hand-rolled engine rather than reveal.js (MIT) or Slidev:
  * the deck already has a fixed 16:9 geometry and a build order computed in Python (the same spec as the
    PPTX), so we need ~250 lines of navigation/scaling/build JS, not a framework and its plugin model;
  * one file with zero external URLs is a hard requirement (offline board rooms, e-mail attachments);
    embedding reveal.js would add ~100 KB of JS/CSS we do not use and a second build/fragment model to keep
    in sync with the PPTX click order;
  * charts are generated as inline SVG by Python, so the numbers in the HTML are the same numbers, with the
    same formatting, as the native PPTX charts.
Techniques borrowed (re-implemented, not copied): fixed stage scaled with ``min(W/1600, H/900)``, staggered
fade-up reveals with an ease-out curve, ``transform-box: fill-box`` bar growth, ``prefers-reduced-motion``
short-circuit and an ``@page``-sized print stylesheet (patterns from frontend-slides and
mckinsey-style-visualization-skill, both MIT).
"""

from __future__ import annotations

import base64
import html
import json
import re
from pathlib import Path
from typing import Any

from . import theme as T
from .spec import DeckSpec, Element, SlideSpec
from .theme import fmt_val

PX = T.PX_PER_IN
PT = PX / 72  # px per point
STAGE_W, STAGE_H = round(T.SLIDE_W * PX), round(T.SLIDE_H * PX)


def esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def px(v: float) -> str:
    return f"{v * PX:.1f}"


def fs(pt: float) -> str:
    return f"calc({pt * PT:.2f}px * var(--fs))"


def _c(h: str) -> str:
    return "#" + h.lstrip("#")


def _box_style(e: Element, extra: str = "") -> str:
    b = e.box
    return f"left:{px(b.x)}px;top:{px(b.y)}px;width:{px(b.w)}px;height:{px(b.h)}px;{extra}"


def _attrs(e: Element) -> str:
    return f'data-step="{e.step}" data-role="{esc(e.role)}" data-kind="{e.kind}" id="{esc(e.id)}"'


# ----------------------------------------------------------------------------- element renderers
def r_text(e: Element) -> str:
    d = e.data
    jc = {"t": "flex-start", "m": "center", "b": "flex-end"}[d.get("anchor", "t")]
    ta = {"l": "left", "c": "center", "r": "right"}[d.get("align", "l")]
    style = (
        f"font-size:{fs(d.get('size', 12))};color:{_c(d.get('color', T.INK))};font-weight:{700 if d.get('bold') else 400};"
        f"justify-content:{jc};text-align:{ta};"
    )
    if d.get("fill"):
        style += f"background:{_c(d['fill'])};"
    if d.get("line"):
        style += f"border:1px solid {_c(d['line'])};"
    tag = "h1" if e.role == "title" else ("p" if e.role in ("takeaway", "subtitle") else "div")
    return f'<{tag} class="el text r-{esc(e.role)}" {_attrs(e)} style="{_box_style(e, style)}"><span>{esc(d.get("text", ""))}</span></{tag}>'


def r_rect(e: Element) -> str:
    d = e.data
    st = f"background:{_c(d.get('fill', T.GREY_100))};"
    if d.get("line"):
        st += f"border:1px solid {_c(d['line'])};"
    return f'<div class="el rect r-{esc(e.role)}" aria-hidden="true" {_attrs(e)} style="{_box_style(e, st)}"></div>'


def r_bullets(e: Element) -> str:
    d = e.data
    head = ""
    if d.get("heading"):
        hh = d.get("head_h", 0.55)
        head = (
            f'<h2 style="font-size:{fs(d.get("heading_size", 13.5))};height:{(hh - 0.13) * PX:.1f}px">{esc(d["heading"])}</h2>'
            f'<span class="rule" aria-hidden="true" style="top:{(hh - 0.12) * PX:.1f}px"></span>'
        )
    lis = "".join(
        f'<li style="--i:{i}"><span class="mk" aria-hidden="true" style="color:{_c(d.get("marker_color", T.ACCENT))};'
        f'font-size:{fs(max(T.MIN_FONT_PT, d.get("size", 12) - 4))}">{esc(d.get("marker", "■"))}</span>'
        f"<span>{esc(b)}</span></li>"
        for i, b in enumerate(d.get("bullets", []))
    )
    st = f"font-size:{fs(d.get('size', 12))};color:{_c(d.get('color', T.INK))};"
    return f'<div class="el bullets" {_attrs(e)} style="{_box_style(e, st)}">{head}<ul>{lis}</ul></div>'


def r_table(e: Element) -> str:
    d = e.data
    rows = d["rows"]
    widths = d.get("col_w") or [1] * len(rows[0])
    tot = sum(widths)
    cols = "".join(f'<col style="width:{w / tot * 100:.2f}%">' for w in widths)
    hot_rows, hot_col = set(d.get("hot_rows", [])), d.get("hot_col")
    head = "".join(f'<th scope="col">{esc(c)}</th>' for c in rows[0])
    body = []
    for i, row in enumerate(rows[1:], 1):
        cells = []
        for j, c in enumerate(row):
            hot = i in hot_rows and (hot_col is None or j == hot_col)
            tag = 'th scope="row"' if j == 0 else "td"
            cells.append(f"<{tag}{' class="hot"' if hot else ''}>{esc(c)}</{tag.split()[0]}>")
        body.append(f'<tr style="--i:{i}">{"".join(cells)}</tr>')
    st = f"font-size:{fs(d.get('size', 10))};"
    rh = e.box.h / len(rows) * PX
    return (
        f'<div class="el table" {_attrs(e)} style="{_box_style(e, st)}"><table style="--rh:{rh:.1f}px">'
        f"<colgroup>{cols}</colgroup><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


# ----------------------------------------------------------------------------- charts (SVG)
def _svg_open(w: float, h: float, label: str) -> str:
    return f'<svg viewBox="0 0 {w:.1f} {h:.1f}" width="{w:.1f}" height="{h:.1f}" role="img" aria-label="{esc(label)}">'


def _wrap_words(text: str, max_px: float, size_pt: float) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        cand = f"{cur} {w}".strip()
        if T.text_width_in(cand, size_pt) * PX <= max_px or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    return [*lines, cur] if cur else lines


def chart_columns(e: Element) -> str:
    """Waterfall, stacked and clustered columns."""
    d = e.data
    W, H = e.box.w * PX, e.box.h * PX
    cats = d["categories"]
    n = len(cats)
    legend_h = 26 if d.get("legend") else 0
    top, bottom = 22, 46 + legend_h
    ph = H - top - bottom
    bars: list[tuple[int, float, float, str, str, int]] = []  # (cat, y0 value, y1 value, colour, label, series)
    if d["type"] == "waterfall":
        run = 0.0
        vals = []
        if d.get("start") is not None:
            vals.append((0.0, d["start"]))
            run = d["start"]
        for s in d["steps"]:
            vals.append((run, run + s))
            run += s
        vals.append((0.0, d.get("total", run)))
        cols = d.get("colors") or [T.GREY_500] * len(vals)
        for i, (a, b) in enumerate(vals):
            bars.append((i, a, b, cols[i], fmt_val(b - a, d), 0))
        series_n = 1
        connectors = [(i, vals[i][1]) for i in range(len(vals) - 1)]
    else:
        stacked = d["type"] == "stacked_column"
        series = d["series"]
        series_n = 1 if stacked else len(series)
        pos = [0.0] * n
        neg = [0.0] * n
        for si, s in enumerate(series):
            cols = s.get("colors") or [s.get("color", T.GREY_500)] * n
            for i, v in enumerate(s["values"]):
                if stacked:
                    a = pos[i] if v >= 0 else neg[i]
                    b = a + v
                    if v >= 0:
                        pos[i] = b
                    else:
                        neg[i] = b
                else:
                    a, b = 0.0, v
                bars.append((i, a, b, cols[i], fmt_val(v, d), si))
        connectors = []
    lo = min(0.0, *(min(a, b) for _, a, b, *_ in bars))
    hi = max(0.0, *(max(a, b) for _, a, b, *_ in bars), (d.get("ref_line") or {}).get("value", 0))
    span = (hi - lo) or 1.0
    y = lambda v: top + (hi - v) / span * ph
    slot = (W - 10) / n
    group_w = slot * 0.62
    bw = group_w / series_n
    out = [_svg_open(W, H, f"Chart: {', '.join(cats)}")]
    out.append(f'<line class="axis" x1="0" x2="{W:.1f}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    for k, (ci, a, b, col, lab, si) in enumerate(bars):
        x0 = 5 + ci * slot + (slot - group_w) / 2 + (0 if series_n == 1 else si * bw)
        y_top, y_bot = y(max(a, b)), y(min(a, b))
        h = max(y_bot - y_top, 0.8)
        light = T.luminance(col) >= 0.3
        out.append(
            f'<g class="bar" style="--k:{k}"><rect class="grow-y{" neg" if b < a else ""}" x="{x0:.1f}" y="{y_top:.1f}" '
            f'width="{bw - 2:.1f}" height="{h:.1f}" fill="{_c(col)}"/>'
        )
        inside = d["type"] != "clustered_column" and h > 18
        if inside:
            ty = y_top + 14 if d["type"] == "waterfall" else y_top + h / 2 + 4
            fill = T.INK if light else T.WHITE
        else:
            ty = y_top - 5 if b >= a else y_bot + 13
            fill = T.INK
        out.append(
            f'<text class="val" x="{x0 + (bw - 2) / 2:.1f}" y="{ty:.1f}" fill="{_c(fill)}" text-anchor="middle" '
            f'font-weight="700" font-size="{(10 if d["type"] == "waterfall" else 9) * PT:.1f}">{esc(lab)}</text></g>'
        )
    for i, v in connectors:
        x1 = 5 + i * slot + (slot + group_w) / 2 - 2
        x2 = 5 + (i + 1) * slot + (slot - group_w) / 2
        out.append(f'<line class="conn" style="--k:{i}" x1="{x1:.1f}" x2="{x2:.1f}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>')
    rl = d.get("ref_line")
    if rl:
        out.append(
            f'<g class="ref"><line x1="0" x2="{W:.1f}" y1="{y(rl["value"]):.1f}" y2="{y(rl["value"]):.1f}"/>'
            f'<text x="{W - 4:.1f}" y="{y(rl["value"]) - 5:.1f}" text-anchor="end">{esc(rl["label"])}</text></g>'
        )
    for i, c in enumerate(cats):
        cx = 5 + i * slot + slot / 2
        for li, line in enumerate(_wrap_words(c, slot - 6, 9)[:3]):
            out.append(
                f'<text class="cat" x="{cx:.1f}" y="{y(min(0, lo)) + 16 + li * 14:.1f}" text-anchor="middle">{esc(line)}</text>'
            )
    if d.get("legend") and d["type"] != "waterfall":
        lx = 5.0
        for s in d["series"]:
            col = (s.get("colors") or [s.get("color", T.GREY_500)])[-1]
            out.append(f'<rect x="{lx:.1f}" y="{H - 16:.1f}" width="11" height="11" fill="{_c(col)}"/>')
            out.append(f'<text class="leg" x="{lx + 15:.1f}" y="{H - 6:.1f}">{esc(s["name"])}</text>')
            lx += 15 + T.text_width_in(s["name"], 9) * PX + 20
    out.append("</svg>")
    return "".join(out)


def chart_bars(e: Element) -> str:
    """Horizontal bars: range/bullet chart (stacked with hidden base) and clustered (tornado)."""
    d = e.data
    W, H = e.box.w * PX, e.box.h * PX
    cats = d["categories"]
    n = len(cats)
    label_w = min(W * 0.42, 250)
    legend_h = 24 if d.get("legend") else 0
    axis_h = 34 if d.get("axis_title") else 18
    top = 6
    ph = H - top - axis_h - legend_h
    pw = W - label_w - 12
    series = d["series"]
    stacked = d["type"] == "range_bar"
    if stacked:
        lo = d.get("axis_min", 0)
        hi = d.get("axis_max") or max(sum(s["values"][i] for s in series) for i in range(n))
    else:
        vals = [v for s in series for v in s["values"]]
        lo, hi = min(0.0, *vals), max(0.0, *vals)
    span = (hi - lo) or 1.0
    x = lambda v: label_w + (v - lo) / span * pw
    slot = ph / n
    out = [_svg_open(W, H, f"Chart: {', '.join(cats)}")]
    if stacked:
        for t in range(int(lo), int(hi) + 1, 25):
            out.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top}" y2="{top + ph:.1f}"/>')
            out.append(f'<text class="tick" x="{x(t):.1f}" y="{top + ph + 13:.1f}" text-anchor="middle">{t}%</text>')
    out.append(f'<line class="axis" x1="{x(0):.1f}" x2="{x(0):.1f}" y1="{top}" y2="{top + ph:.1f}"/>')
    k = 0
    for i, c in enumerate(cats):
        cy = top + i * slot
        lines = _wrap_words(c, label_w - 10, 9)[:2]
        for li, line in enumerate(lines):
            yy = cy + slot / 2 + 4 + (li - (len(lines) - 1) / 2) * 13
            out.append(f'<text class="cat" x="{label_w - 8:.1f}" y="{yy:.1f}" text-anchor="end">{esc(line)}</text>')
        if stacked:
            run = lo
            bh = slot * 0.58
            for s in series:
                v = s["values"][i]
                if not s.get("hidden") and v > 0:
                    col = (s.get("colors") or [s.get("color", T.GREY_500)] * n)[i]
                    out.append(
                        f'<rect class="grow-x" style="--k:{k}" x="{x(run):.1f}" y="{cy + (slot - bh) / 2:.1f}" '
                        f'width="{max(x(run + v) - x(run), 1):.1f}" height="{bh:.1f}" fill="{_c(col)}"/>'
                    )
                    k += 1
                run += v
            labels = series[1].get("labels") or []
            if i < len(labels):
                where = (series[1].get("label_pos") or ["gap"] * len(labels))[i]
                b0, r0 = series[0]["values"][i], series[1]["values"][i]
                if where == "gap":
                    lx, anchor, fill = x(b0 + r0) + 6, "start", T.INK
                elif where == "base":
                    lx, anchor, fill = x(b0) - 6, "end", T.INK
                else:
                    lx, anchor, fill = x(b0 + r0 / 2), "middle", T.WHITE
                out.append(
                    f'<text class="val" style="--k:{k}" x="{lx:.1f}" y="{cy + slot / 2 + 4:.1f}" fill="{_c(fill)}" '
                    f'text-anchor="{anchor}" font-weight="700" font-size="{8.5 * PT:.1f}">{esc(labels[i])}</text>'
                )
        else:
            m = len(series)
            bh = slot * 0.7 / m
            for si, s in enumerate(series):
                v = s["values"][i]
                col = (s.get("colors") or [s.get("color", T.GREY_500)] * n)[i]
                x0, x1 = sorted([x(0), x(v)])
                yy = cy + slot * 0.15 + (0 if d.get("overlap") else si * bh)
                h = bh if not d.get("overlap") else slot * 0.6
                out.append(
                    f'<rect class="grow-x{" neg" if v < 0 else ""}" style="--k:{k}" x="{x0:.1f}" y="{yy:.1f}" '
                    f'width="{max(x1 - x0, 1):.1f}" height="{h:.1f}" fill="{_c(col)}"/>'
                )
                tx = x1 + 4 if v >= 0 else x0 - 4
                out.append(
                    f'<text class="val" style="--k:{k}" x="{tx:.1f}" y="{yy + h / 2 + 4:.1f}" '
                    f'text-anchor="{"start" if v >= 0 else "end"}">{esc(fmt_val(v, d))}</text>'
                )
                k += 1
    rl = d.get("ref_line")
    if rl:
        out.append(
            f'<g class="ref"><line x1="{x(rl["value"]):.1f}" x2="{x(rl["value"]):.1f}" y1="{top - 2}" y2="{top + ph:.1f}"/></g>'
        )
    if d.get("axis_title"):
        out.append(
            f'<text class="tick" x="{label_w + pw / 2:.1f}" y="{top + ph + 29:.1f}" text-anchor="middle">{esc(d["axis_title"])}</text>'
        )
    if d.get("legend"):
        lx = label_w
        for s in series:
            col = (s.get("colors") or [s.get("color", T.GREY_500)])[-1]
            out.append(f'<rect x="{lx:.1f}" y="{H - 15:.1f}" width="11" height="11" fill="{_c(col)}"/>')
            out.append(f'<text class="leg" x="{lx + 15:.1f}" y="{H - 5:.1f}">{esc(s["name"])}</text>')
            lx += 15 + T.text_width_in(s["name"], 9) * PX + 20
    out.append("</svg>")
    return "".join(out)


def r_chart(e: Element) -> str:
    body = chart_bars(e) if e.data["type"] in ("range_bar", "clustered_bar") else chart_columns(e)
    return f'<figure class="el chart" {_attrs(e)} style="{_box_style(e)}">{body}</figure>'


# ----------------------------------------------------------------------------- diagrams
def r_flow(e: Element) -> str:
    d = e.data
    W, H = e.box.w * PX, e.box.h * PX
    sw, sh = d["stage_w"] * PX, T.FLOW_STAGE_H * PX
    out = [_svg_open(W, H, "Process flow: " + " to ".join(s["label"] for s in d["stages"]))]
    cy = sh / 2
    # conveyor + moving stock (decorative, hidden from assistive tech)
    out.append(f'<line class="track" x1="4" x2="{W - 4:.1f}" y1="{cy:.1f}" y2="{cy:.1f}" aria-hidden="true"/>')
    for i, st in enumerate(d["stages"]):
        x = st["x"] * PX
        hot = st.get("hot")
        out.append(
            f'<g class="stage{" hot" if hot else ""}" style="--k:{i}"><rect x="{x:.1f}" y="1" width="{sw:.1f}" height="{sh - 2:.1f}" rx="10" '
            f'fill="{_c(T.ACCENT_SOFT if hot else T.GREY_100)}" stroke="{_c(T.ACCENT if hot else T.GREY_300)}" stroke-width="{2 if hot else 1}"/>'
            f'<text x="{x + sw / 2:.1f}" y="{sh / 2 - 3:.1f}" text-anchor="middle" class="st-l" fill="{_c(T.ACCENT if hot else T.NAVY)}">{esc(st["label"])}</text>'
            f'<text x="{x + sw / 2:.1f}" y="{sh / 2 + 17:.1f}" text-anchor="middle" class="st-s">{esc(st.get("sub", ""))}</text></g>'
        )
        if i < len(d["stages"]) - 1:
            ax = x + sw + 12
            aw = T.FLOW_ARROW * PX - 24
            out.append(
                f'<path class="arrow" d="M{ax:.1f} {cy - 6:.1f} h{aw - 12:.1f} v-8 l12 14 l-12 14 v-8 h-{aw - 12:.1f} z" fill="{_c(T.GREY_300)}"/>'
            )
    dots = []
    for j in range(7):
        dots.append(f'<circle class="stock" r="6" cx="0" cy="{cy:.1f}" style="--d:{j * 0.9:.1f}s;--w:{W:.0f}px"/>')
    out.append(f'<g class="stock-g" aria-hidden="true">{"".join(dots)}</g>')
    # waste: some stock drops out between store and shelf
    waste = next((p for p in d["pains"] if p.get("kind") == "waste"), None)
    if waste:
        wx = (waste["x"] + T.FLOW_PAIN_W / 2) * PX
        out.append(
            f'<circle class="waste" r="6" cx="{wx:.1f}" cy="{cy:.1f}" aria-hidden="true"/>'
            f'<circle class="waste w2" r="6" cx="{wx:.1f}" cy="{cy:.1f}" aria-hidden="true"/>'
        )
    py = sh + 0.16 * PX
    ph = H - py - 0.2 * PX
    pw = T.FLOW_PAIN_W * PX
    for i, pn in enumerate(d["pains"]):
        x = pn["x"] * PX
        hot = pn.get("hot")
        col = T.ACCENT if hot else T.GREY_300
        out.append(
            f'<g class="pain{" hot" if hot else ""}" style="--k:{i}"><line x1="{x + pw / 2:.1f}" x2="{x + pw / 2:.1f}" y1="{sh:.1f}" y2="{py:.1f}" stroke="{_c(col)}" stroke-width="2"/>'
            f'<rect x="{x:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="#fff" stroke="{_c(col)}" stroke-width="{2 if hot else 1}"/>'
            f'<text x="{x + pw / 2:.1f}" y="{py + ph / 2 - 15:.1f}" text-anchor="middle" class="p-k" fill="{_c(T.ACCENT if hot else T.GREY_700)}">{esc(pn["kind"].upper())}</text>'
            f'<text x="{x + pw / 2:.1f}" y="{py + ph / 2 + 7:.1f}" text-anchor="middle" class="p-v" fill="{_c(T.ACCENT if hot else T.NAVY)}">{esc(pn["value"])}</text>'
            f'<text x="{x + pw / 2:.1f}" y="{py + ph / 2 + 25:.1f}" text-anchor="middle" class="p-l">{esc(pn["label"])}</text></g>'
        )
    out.append(f'<text class="cap" x="{W:.1f}" y="{H - 3:.1f}" text-anchor="end">{esc(d.get("caption", ""))}</text>')
    out.append("</svg>")
    return f'<figure class="el flow" {_attrs(e)} style="{_box_style(e)}">{"".join(out)}</figure>'


def r_gantt(e: Element) -> str:
    d = e.data
    b = e.box
    W, H = b.w * PX, b.h * PX
    months = d["months"]
    axis_h = 0.3 * PX
    n_bars, n_marks = len(d["rows"]), len(d.get("marks", []))
    lanes = 1 + max((w.get("lane", 0) for w in d.get("windows", [])), default=-1)
    win_h = 0.22 * PX * lanes
    unit = (H - axis_h - win_h) / max(n_bars * 2.0 + n_marks * 1.0, 1)
    bar_pitch, mark_pitch = min(unit * 2.0, 0.8 * PX), min(unit, 0.42 * PX)
    mx = lambda m: m / months * W
    rows_h = n_bars * bar_pitch + n_marks * mark_pitch
    out = [_svg_open(W, H, "Timeline: " + "; ".join(r["label"] for r in d["rows"]))]
    for w in d.get("windows", []):
        out.append(
            f'<rect class="win" x="{mx(w["start"]):.1f}" y="{axis_h:.1f}" width="{max(mx(w["end"]) - mx(w["start"]), 3):.1f}" '
            f'height="{rows_h:.1f}" fill="{_c(T.GREY_100 if w.get("kind") == "prep" else T.ACCENT_SOFT)}"/>'
        )
    labels = d.get("tick_labels") or [f"M{t}" for t in d["ticks"]]
    for t, lab in zip(d["ticks"], labels, strict=False):
        anchor = "start" if t == 0 else ("end" if t == months else "middle")
        out.append(f'<text class="tick" x="{mx(t):.1f}" y="{0.2 * PX:.1f}" text-anchor="{anchor}">{esc(lab)}</text>')
        out.append(
            f'<line class="grid" x1="{mx(t):.1f}" x2="{mx(t):.1f}" y1="{axis_h - 5:.1f}" y2="{axis_h + rows_h:.1f}"/>'
        )
    y = axis_h
    for i, r in enumerate(d["rows"]):
        hot = r.get("hot")
        out.append(
            f'<text class="g-l{" hot" if hot else ""}" x="2" y="{y + 17:.1f}">{esc(r["label"])}</text>'
            f'<rect class="grow-x" style="--k:{i}" x="{mx(r["start"]) + 2:.1f}" y="{y + 0.34 * PX:.1f}" '
            f'width="{max(mx(r["end"]) - mx(r["start"]) - 4, 4):.1f}" height="{min(0.26 * PX, bar_pitch - 0.4 * PX):.1f}" '
            f'fill="{_c(T.ACCENT if hot else T.GREY_500)}" rx="3"/>'
        )
        y += bar_pitch
    for i, m in enumerate(d.get("marks", [])):
        hot = m.get("hot")
        col = _c(T.ACCENT if hot else T.NAVY)
        cy = y + mark_pitch / 2
        for pt in m["points"]:
            cx = mx(pt)
            out.append(
                f'<path class="pop" style="--k:{n_bars + i}" d="M{cx:.1f} {cy - 11:.1f} l11 11 l-11 11 l-11 -11 z" fill="{col}"/>'
            )
        last, first = mx(max(m["points"])), mx(min(m["points"]))
        tw = T.text_width_in(m["text"], 9, hot) * PX + 10
        if last + 16 + tw <= W:
            tx, anchor = last + 16, "start"
        else:
            tx, anchor = first - 16, "end"
        out.append(
            f'<text class="g-m{" hot" if hot else ""}" style="--k:{n_bars + i}" x="{tx:.1f}" y="{cy + 5:.1f}" text-anchor="{anchor}" fill="{col}">{esc(m["text"])}</text>'
        )
        y += mark_pitch
    for w in d.get("windows", []):
        if w.get("text", w["label"]):
            yy = y + 18 + w.get("lane", 0) * 0.22 * PX
            out.append(
                f'<text class="w-l" x="{mx(w["start"]) + 2:.1f}" y="{yy:.1f}">{esc(w.get("text", w["label"]))}</text>'
            )
    out.append("</svg>")
    return f'<figure class="el gantt" {_attrs(e)} style="{_box_style(e)}">{"".join(out)}</figure>'


_NUM = re.compile(r"[-−]?\d[\d,]*\.?\d*")


def r_tiles(e: Element) -> str:
    d = e.data
    mode = d.get("mode", "tiles")
    if mode == "tracker":
        chips = "".join(
            f'<li class="{"on" if t["on"] else ""}"{' aria-current="step"' if t["on"] else ""}>{esc(t["label"])}</li>'
            for t in d["tiles"]
        )
        return f'<nav class="el tracker" aria-label="Storyline" {_attrs(e)} style="{_box_style(e, f"font-size:{fs(8)}")}"><ol>{chips}</ol></nav>'
    if mode == "list":
        items = "".join(
            f'<li style="--i:{i}"><span>{esc(t["label"])}</span><b>{esc(t["value"])}</b></li>'
            for i, t in enumerate(d["tiles"])
        )
        st = f"font-size:{fs(10.5)};color:{_c(d.get('color', T.WHITE))}"
        return f'<ul class="el kpi-list" {_attrs(e)} style="{_box_style(e, st)}">{items}</ul>'
    tiles = []
    n = max(len(d["tiles"]), 1)
    tile_w = (e.box.w - 0.15 * (n - 1)) / n
    for i, t in enumerate(d["tiles"]):
        v = t["value"]
        m = _NUM.search(v)
        num = f' data-num="{esc(m.group(0))}"' if m else ""
        vs = T.tile_value_size(v, tile_w)
        tiles.append(
            f'<div class="tile{" hot" if t.get("hot") else ""}" style="--i:{i}"><div class="v" style="font-size:{fs(vs)}"{num}>{esc(v)}</div>'
            f'<div class="l" style="font-size:{fs(9)}">{esc(t["label"])}</div></div>'
        )
    return f'<div class="el tiles" {_attrs(e)} style="{_box_style(e, f"--n:{len(tiles)}")}">{"".join(tiles)}</div>'


def r_capbar(e: Element) -> str:
    d = e.data
    cap = d["cap"] or sum(s["value"] for s in d["segments"]) or 1.0
    total = sum(s["value"] for s in d["segments"])
    full = max(cap, total) / 0.92
    segs = "".join(
        f'<span class="seg" style="--k:{i};width:{s["value"] / full * 100:.2f}%;background:{_c(s["color"])}"></span>'
        for i, s in enumerate(d["segments"])
    )
    legend = "".join(f'<li><i style="background:{_c(s["color"])}"></i>{esc(s["label"])}</li>' for s in d["segments"])
    return (
        f'<div class="el capbar" {_attrs(e)} style="{_box_style(e, f"font-size:{fs(8.5)}")}">'
        f'<div class="cb-total" style="font-size:{fs(9)};max-width:{max(cap / full * 100 - 22, 20):.1f}%">{esc(d.get("total_label", ""))}</div>'
        f'<div class="cb-track" style="width:{cap / full * 100:.2f}%"></div><div class="cb-segs">{segs}</div>'
        f'<div class="cb-cap" style="left:{cap / full * 100:.2f}%"><span>{esc(d.get("cap_label", ""))}</span></div>'
        f'<ul class="cb-leg">{legend}</ul></div>'
    )


RENDER = {
    "text": r_text,
    "rect": r_rect,
    "bullets": r_bullets,
    "table": r_table,
    "chart": r_chart,
    "flow": r_flow,
    "gantt": r_gantt,
    "tiles": r_tiles,
    "capbar": r_capbar,
}


def render_slide(s: SlideSpec, total: int) -> str:
    els = "".join(RENDER[e.kind](e) for e in s.elements)
    cls = "slide dark" if s.kind == "title" else "slide"
    return (
        f'<section class="{cls}" id="{esc(s.id)}" data-steps="{s.steps}" data-visual="{esc(s.visual or "")}" '
        f'aria-roledescription="slide" aria-label="Slide {s.index} of {total}: {esc(s.title)}">{els}'
        f'<aside class="notes" hidden>{esc(s.notes)}</aside></section>'
    )


CSS = r"""
__FONTFACE__
:root{--fs:.95;--gold:#__GOLD__;--ease:cubic-bezier(.16,1,.3,1);--accent:#__ACCENT__;--navy:#__NAVY__;--ink:#__INK__;--g7:#__G7__;--g3:#__G3__;--g2:#__G2__;--g1:#__G1__;--stage-w:__W__px;--stage-h:__H__px}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#0e1424;font-family:__FONT__;color:var(--ink);-webkit-font-smoothing:antialiased}
#viewport{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;overflow:hidden}
#stage{position:relative;width:var(--stage-w);height:var(--stage-h);flex:none;transform-origin:center center}
.slide{position:absolute;inset:0;background:#fff;overflow:hidden;opacity:0;visibility:hidden;transition:opacity .45s var(--ease),visibility 0s .45s}
.slide.current{opacity:1;visibility:visible;transition:opacity .45s var(--ease)}
.slide.dark{background:var(--navy)}
.el{position:absolute;margin:0}
.el[data-step]:not([data-step="0"]){opacity:0;transform:translateY(14px);transition:opacity .55s var(--ease),transform .7s var(--ease)}
.el.shown{opacity:1!important;transform:none!important}
.text{display:flex;flex-direction:column;padding:3.6px 6px;line-height:1.2;overflow:hidden}
h1.text{letter-spacing:-.01em}
.r-sticker{letter-spacing:.06em;border-radius:3px}
.bullets{overflow:hidden;line-height:1.2}
.bullets h2{margin:0;display:flex;align-items:flex-end;padding:0 6px 6px;color:var(--navy);font-weight:700;line-height:1.15}
.bullets .rule{position:absolute;left:6px;width:72px;height:3.6px;background:var(--accent)}
.bullets ul{list-style:none;margin:0;padding:16px 6px 0}
.bullets li{display:flex;gap:.55em;margin:0 0 10px;opacity:1}
.bullets li .mk{flex:none;line-height:1.75}
.el[data-step]:not([data-step="0"]) li{opacity:0;transform:translateX(-10px);transition:opacity .45s var(--ease),transform .6s var(--ease);transition-delay:calc(var(--i) * 90ms + 120ms)}
.el[data-step].shown li{opacity:1;transform:none}
.table table{width:100%;border-collapse:collapse;table-layout:fixed}
.table th,.table td{height:var(--rh);padding:2px 6px;text-align:left;vertical-align:middle;font-weight:400;overflow:hidden}
.table thead th{background:var(--navy);color:#fff;font-weight:700}
.table tbody tr:nth-child(odd){background:#fff}.table tbody tr:nth-child(even){background:var(--g1)}
.table tbody th{font-weight:600}
.table .hot{color:var(--accent);font-weight:700}
.el[data-step]:not([data-step="0"]) tbody tr{opacity:0;transition:opacity .4s ease;transition-delay:calc(var(--i) * 60ms + 150ms)}
.el[data-step].shown tbody tr{opacity:1}
svg{display:block;overflow:visible;font-family:inherit;fill:var(--ink)}
svg text{font-size:15px}
svg .cat,svg .leg,svg .tick{fill:#3A4150;font-size:15px}
svg .axis{stroke:var(--g3);stroke-width:1.5}
svg .grid{stroke:var(--g2);stroke-width:1}
svg .conn{stroke:var(--g7);stroke-width:1;stroke-dasharray:3 3}
svg .ref line{stroke:var(--navy);stroke-width:2;stroke-dasharray:6 4}
svg .ref text{fill:var(--navy);font-weight:700;font-size:14px}
.grow-y{transform-box:fill-box;transform-origin:50% 100%}
.grow-y.neg{transform-origin:50% 0}
.grow-x{transform-box:fill-box;transform-origin:0 50%}
.grow-x.neg{transform-origin:100% 50%}
.pop{transform-box:fill-box;transform-origin:50% 50%}
.el:not(.shown) .grow-y{transform:scaleY(.001)}
.el:not(.shown) .grow-x{transform:scaleX(.001)}
.el:not(.shown) .pop{transform:scale(0)}
.el:not(.shown) .val,.el:not(.shown) .g-m,.el:not(.shown) .conn{opacity:0}
.el.shown .grow-y,.el.shown .grow-x,.el.shown .pop{transition:transform .85s cubic-bezier(.77,0,.175,1);transition-delay:calc(var(--k) * 110ms + 150ms)}
.el.shown .val,.el.shown .g-m,.el.shown .conn{opacity:1;transition:opacity .5s ease;transition-delay:calc(var(--k) * 110ms + 700ms)}
.flow .track{stroke:var(--g2);stroke-width:3}
.flow .st-l{font-size:21px;font-weight:700}.flow .st-s{font-size:15px;fill:var(--g7)}
.flow .p-v{font-size:22px;font-weight:700}.flow .p-k{font-size:13.3px;font-weight:700;letter-spacing:.05em}.flow .p-l{font-size:14px;fill:var(--g7)}.flow .cap{font-size:13.3px;fill:var(--g7)}
.flow .stock{fill:#3A4150;opacity:0}
.flow.shown .stock{animation:flow 6.3s linear infinite;animation-delay:var(--d)}
@keyframes flow{0%{transform:translateX(0);opacity:0}4%{opacity:.85}96%{opacity:.85}100%{transform:translateX(var(--w));opacity:0}}
.flow .waste{fill:var(--accent);opacity:0}
.flow.shown .waste{animation:drop 3.2s ease-in infinite 1.2s}.flow.shown .waste.w2{animation-delay:2.8s}
@keyframes drop{0%{transform:translateY(0);opacity:0}15%{opacity:.9}100%{transform:translateY(60px);opacity:0}}
.flow .stage,.flow .pain{opacity:0;transition:opacity .5s ease;transition-delay:calc(var(--k) * 160ms)}
.flow.shown .stage,.flow.shown .pain{opacity:1}
.flow.shown .pain{transition-delay:calc(var(--k) * 140ms + 700ms)}
.flow.shown .stage.hot rect,.flow.shown .pain.hot rect{animation:pulse 2.2s ease-in-out infinite 1.6s}
@keyframes pulse{0%,100%{stroke-width:2;filter:none}50%{stroke-width:4;filter:drop-shadow(0 0 6px rgba(37,87,214,.55))}}
.gantt .g-l{font-size:15px}.gantt .g-l.hot{fill:var(--accent);font-weight:700}
.gantt .g-m{font-size:15px}.gantt .g-m.hot{font-weight:700}.gantt .w-l{fill:var(--accent);font-weight:700;font-size:13.3px}
.tiles{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:18px}
.tile{background:var(--g1);border-top:6px solid var(--g3);padding:6px 12px;display:flex;flex-direction:column;gap:4px;overflow:hidden}
.tile.hot{border-top-color:var(--accent)}
.tile .v{font-weight:700;color:var(--navy);line-height:1.15}.tile.hot .v{color:var(--accent)}
.tile .l{color:var(--g7);line-height:1.2}
.el[data-step]:not([data-step="0"]) .tile{opacity:0;transform:translateY(12px);transition:opacity .5s var(--ease),transform .7s var(--ease);transition-delay:calc(var(--i) * 110ms + 100ms)}
.el[data-step].shown .tile{opacity:1;transform:none}
.tracker ol{list-style:none;margin:0;padding:0;display:flex;gap:5px;height:100%;align-items:center}
.tracker li{color:#5E6675;padding:0 11px;position:relative;white-space:nowrap}
.tracker li.on{color:var(--navy);font-weight:700}
.tracker li.on::after{content:"";position:absolute;left:7px;right:7px;bottom:-5px;height:3.6px;background:var(--accent)}
.kpi-list{list-style:none;margin:0;padding:0}
.kpi-list li{display:flex;justify-content:space-between;height:62.4px;gap:12px}
.kpi-list b{white-space:nowrap}
.el[data-step]:not([data-step="0"]) .kpi-list li,.kpi-list[data-step]:not([data-step="0"]) li{opacity:0;transition:opacity .45s ease;transition-delay:calc(var(--i) * 70ms + 100ms)}
.kpi-list[data-step].shown li{opacity:1}
.capbar .cb-total{color:var(--navy);font-weight:700;height:29px}
.capbar .cb-track{position:absolute;top:31px;left:0;height:31px;background:var(--g1)}
.capbar .cb-segs{position:absolute;top:31px;left:0;right:0;height:31px;display:flex}
.capbar .seg{display:block;height:100%;transform-origin:0 50%}
.capbar:not(.shown) .seg{transform:scaleX(0)}
.capbar.shown .seg{transition:transform .8s cubic-bezier(.77,0,.175,1);transition-delay:calc(var(--k) * 260ms + 200ms)}
.capbar .cb-cap{position:absolute;top:21px;height:50px;border-left:3.6px solid var(--navy)}
.capbar .cb-cap span{position:absolute;right:-4px;top:-26px;white-space:nowrap;color:var(--navy);font-weight:700}
.capbar .cb-leg{list-style:none;margin:0;padding:0;position:absolute;top:70px;display:flex;gap:18px;color:var(--ink)}
.capbar .cb-leg i{display:inline-block;width:14px;height:14px;margin-right:6px;vertical-align:-2px}
/* premium skin: depth, gradients and type hierarchy on top of the shared geometry */
html,body{background:radial-gradient(1400px 900px at 50% 0%,#16233f 0%,#070d1c 70%)}
#stage{box-shadow:0 40px 120px rgba(0,0,0,.55),0 0 0 1px rgba(255,255,255,.04);border-radius:14px}
.slide{border-radius:14px;transform:scale(.985);transition:opacity .5s var(--ease),transform .8s var(--ease),visibility 0s .5s;
  background:radial-gradient(900px 520px at 100% 0%,rgba(37,87,214,.06),transparent 60%),linear-gradient(180deg,#fff 0%,#fff 72%,#F6F8FB 100%)}
.slide.current{transform:none;transition:opacity .5s var(--ease),transform .8s var(--ease)}
.el[data-step]:not([data-step="0"]){filter:blur(6px)}
.el.shown{filter:none!important;transition:opacity .55s var(--ease),transform .7s var(--ease),filter .6s var(--ease)}
h1.text{letter-spacing:-.025em;font-weight:760!important;line-height:1.08}
.slide:not(.dark) h1.r-title::before{content:"";position:absolute;left:-20px;top:22%;bottom:22%;width:5px;border-radius:3px;background:linear-gradient(180deg,var(--accent),var(--gold))}
.slide:not(.dark) h1.r-title{overflow:visible}
.slide:not(.dark)>.r-decor[style*="top:0.0px"]{background:linear-gradient(90deg,var(--navy) 0%,var(--accent) 65%,var(--gold) 100%)!important}
.r-client,.r-page,.r-footer{letter-spacing:.01em}
.r-sticker{border-radius:999px;letter-spacing:.08em;background:var(--g1)}
.tracker li{border-radius:999px;padding:2px 12px;transition:background .3s}
.tracker li.on{background:#__ACCENT_SOFT__;color:var(--accent)}
.tracker li.on::after{display:none}
.bullets h2{letter-spacing:-.012em;font-weight:720}
.bullets .rule{border-radius:3px;background:linear-gradient(90deg,var(--accent),var(--gold))}
.tile{background:#fff;border:1px solid var(--g2);border-top:0;border-radius:12px;box-shadow:0 8px 24px rgba(11,22,48,.07);position:relative;padding:10px 14px}
.tile::before{content:"";position:absolute;left:0;right:0;top:0;height:5px;background:var(--g3)}
.tile.hot::before{background:linear-gradient(90deg,var(--accent),var(--gold))}
.tile .v{letter-spacing:-.02em;font-weight:760}
.table table{border-radius:10px;overflow:hidden;box-shadow:0 6px 20px rgba(11,22,48,.06);letter-spacing:-.012em}
.table th,.table td{padding:1px 5px;line-height:1.08}
.table thead th{background:linear-gradient(90deg,var(--navy),#13244A);letter-spacing:.01em}
.r-takeaway-band{border-radius:10px;background:linear-gradient(90deg,var(--navy) 0%,#13244A 70%,#1A2F6B 100%)!important;box-shadow:0 10px 28px rgba(11,22,48,.18)}
.r-takeaway-band::before{content:"";position:absolute;left:0;top:0;bottom:0;width:6px;border-radius:10px 0 0 10px;background:linear-gradient(180deg,var(--gold),var(--accent))}
.r-panel{border-radius:12px}
/* title slide: midnight with soft emerald and gold light */
.slide.dark>.r-background{background:radial-gradient(900px 640px at 88% 8%,rgba(37,87,214,.42),transparent 62%),radial-gradient(760px 560px at 0% 100%,rgba(232,182,90,.16),transparent 60%),var(--navy)!important}
.slide.dark>.r-background::after{content:"";position:absolute;inset:0;opacity:.07;background-image:linear-gradient(#fff 1px,transparent 1px),linear-gradient(90deg,#fff 1px,transparent 1px);background-size:60px 60px;-webkit-mask-image:radial-gradient(circle at 70% 30%,#000,transparent 70%);mask-image:radial-gradient(circle at 70% 30%,#000,transparent 70%)}
.slide.dark>.r-decor{background:linear-gradient(90deg,var(--gold),rgba(232,182,90,0))!important;height:6px!important;border-radius:3px}
.slide.dark h1.r-title{letter-spacing:-.03em}
.slide.dark .r-panel{background:rgba(19,36,74,.72)!important;border:1px solid rgba(255,255,255,.08);backdrop-filter:blur(6px);box-shadow:0 20px 50px rgba(0,0,0,.35)}
.slide.dark .r-panel-title{letter-spacing:.02em}
.slide.dark .kpi-list li{border-bottom:1px solid rgba(255,255,255,.08)}
.slide.dark .r-takeaway{color:#fff}
/* HUD */
#hud{position:fixed;left:0;right:0;bottom:0;display:flex;align-items:center;gap:10px;padding:6px 14px;color:#c9d1de;font:13px system-ui,sans-serif;opacity:.0;transition:opacity .3s}
body:hover #hud,#hud:focus-within{opacity:1}
#hud button{background:rgba(255,255,255,.06);color:#fff;border:1px solid rgba(255,255,255,.14);border-radius:999px;backdrop-filter:blur(6px);padding:4px 10px;font:inherit;cursor:pointer}
#hud #b-story{margin-left:auto;color:#fff;text-decoration:none;border:1px solid rgba(255,255,255,.14);border-radius:999px;padding:4px 12px;background:rgba(232,182,90,.12)}
#hud button:focus-visible{outline:2px solid #e8b65a;outline-offset:2px}
#progress{position:fixed;left:0;top:0;height:3px;background:linear-gradient(90deg,var(--accent),var(--gold));width:0;transition:width .4s var(--ease);z-index:3}
#notes-panel{position:fixed;right:0;top:0;bottom:0;width:30vw;background:#f6f7f9;color:#1f2937;padding:20px 22px;overflow:auto;font:16px/1.5 system-ui,sans-serif;box-shadow:-4px 0 16px rgba(0,0,0,.3);display:none}
body.notes #notes-panel{display:block}
body.notes #viewport{right:30vw}
#notes-panel h2{font-size:14px;text-transform:uppercase;letter-spacing:.08em;color:#5E6675;margin:0 0 8px}
#notes-panel .nt{white-space:pre-wrap}
#notes-panel .next{margin-top:18px;color:#5E6675;font-size:14px}
#help{position:fixed;inset:auto 16px 48px auto;background:#fff;color:#111;padding:12px 16px;border-radius:6px;font:14px/1.6 system-ui;display:none;box-shadow:0 6px 20px rgba(0,0,0,.35)}
body.help #help{display:block}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
/* reduced motion: content still builds step by step, but appears without movement */
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{transition-duration:0s!important;transition-delay:0s!important;animation:none!important}
  .el{filter:none!important}.slide{transform:none!important}
  .flow .stock,.flow .waste{display:none}
}
/* reader mode for narrow screens: slides stacked, fully built */
body.reader{overflow:auto;height:auto}
body.reader #viewport{position:static;display:block}
body.reader #stage{transform-origin:0 0;margin:0 auto}
body.reader .slide{position:relative;opacity:1;visibility:visible;margin-bottom:calc(16px / var(--scale))}
body.reader .el{opacity:1!important;transform:none!important;filter:none!important}
body.reader .slide{transform:none}
body.reader #hud{display:none}
/* print / PDF: one slide per page, every build visible, no motion */
@page{size:__W__px __H__px;margin:0}
@media print{
  html,body{background:#fff;height:auto;overflow:visible}
  #viewport{position:static;display:block}
  #stage{transform:none!important;width:__W__px;height:auto}
  .slide{position:relative;opacity:1!important;visibility:visible!important;width:__W__px;height:__H__px;break-after:page;page-break-after:always}
  .el,.el li,.el .tile,.el tbody tr,.el .stage,.el .pain,.el .val,.el .g-m,.el .conn{opacity:1!important;transform:none!important;transition:none!important;filter:none!important}
  #stage{box-shadow:none;border-radius:0}.slide{border-radius:0;transform:none!important}
  .grow-x,.grow-y,.pop,.seg{transform:none!important}
  .flow .stock,.flow .waste{display:none}
  #hud,#progress,#notes-panel,#help{display:none!important}
  *{animation:none!important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""

JS = r"""
(function(){
  'use strict';
  var slides=[].slice.call(document.querySelectorAll('.slide'));
  var stage=document.getElementById('stage'), live=document.getElementById('live');
  var idx=0, step=0, gen=0;
  var reduce=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function fit(){
    var nv=document.body.classList.contains('notes');
    if(window.innerWidth<640&&!nv){document.body.classList.add('reader');}
    else{document.body.classList.remove('reader');}
    var W=window.innerWidth-(nv?window.innerWidth*0.3:0), H=window.innerHeight;
    var s=document.body.classList.contains('reader')?(W-16)/__W__:Math.min(W/__W__,H/__H__);
    stage.style.transform='scale('+s+')';
    document.documentElement.style.setProperty('--scale',s);
    if(document.body.classList.contains('reader')){stage.style.height=(slides.length*(__H__+16))+'px';stage.style.marginBottom=(-(1-s)*slides.length*(__H__+16))+'px';}
    else{stage.style.height='';stage.style.marginBottom='';}
  }
  function steps(i){return parseInt(slides[i].getAttribute('data-steps')||'0',10);}
  function countUp(el){
    if(reduce)return;
    el.querySelectorAll('.v[data-num]').forEach(function(v){
      if(v.dataset.done)return; v.dataset.done=1;
      var orig=v.textContent, raw=v.getAttribute('data-num'), num=parseFloat(raw.replace(/[,−]/g,'').replace('−','-'));
      if(!isFinite(num))return; var dec=(raw.split('.')[1]||'').length, t0=null, dur=900;
      function f(ts){if(!t0)t0=ts;var p=Math.min(1,(ts-t0)/dur);var e=1-Math.pow(1-p,3);
        v.textContent=orig.replace(raw,(raw[0]==='−'?'−':'')+Math.abs(num*e).toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g, raw.indexOf(',')>=0?',':''));
        if(p<1)requestAnimationFrame(f);else v.textContent=orig;}
      requestAnimationFrame(f);
    });
  }
  function apply(){
    var my=++gen;
    slides.forEach(function(s,i){
      var cur=i===idx; s.classList.toggle('current',cur);
      s.setAttribute('aria-hidden',cur?'false':'true');
      if(cur)s.removeAttribute('inert');else s.setAttribute('inert','');
      s.querySelectorAll('.el[data-step]').forEach(function(el){
        var k=parseInt(el.getAttribute('data-step'),10);
        var on=i<idx||(cur&&k<=step)||k===0||document.body.classList.contains('reader');
        if(on&&!el.classList.contains('shown')){
          if(cur&&k>0)setTimeout(function(){if(my===gen){el.classList.add('shown');countUp(el);}},k===step?30:0);
          else el.classList.add('shown');
        } else if(!on){el.classList.remove('shown');}
      });
    });
    document.getElementById('progress').style.width=((idx+(steps(idx)?step/steps(idx):1))/slides.length*100)+'%';
    document.getElementById('count').textContent=(idx+1)+' / '+slides.length;
    var s=slides[idx], n=s.querySelector('.notes');
    document.querySelector('#notes-panel .nt').textContent=n?n.textContent:'';
    var nx=slides[idx+1];
    document.querySelector('#notes-panel .next').textContent=nx?'Next: '+nx.getAttribute('aria-label'):'End of deck';
    var h='#/'+(idx+1)+(step?'/'+step:''); if(location.hash!==h)history.replaceState(null,'',h);
  }
  function announce(){live.textContent=slides[idx].getAttribute('aria-label');}
  function go(i,st){idx=Math.max(0,Math.min(slides.length-1,i));step=Math.max(0,Math.min(st===undefined?0:st,steps(idx)));apply();announce();}
  function next(){if(step<steps(idx)){step++;apply();}else if(idx<slides.length-1){go(idx+1,0);}}
  function prev(){if(step>0){step--;apply();}else if(idx>0){go(idx-1,steps(idx-1));}}
  function fromHash(){var m=location.hash.match(/^#\/(\d+)(?:\/(\d+|all))?/);
    if(m){var i=parseInt(m[1],10)-1;go(i,m[2]==='all'?99:(m[2]?parseInt(m[2],10):0));}else go(0,0);}
  document.addEventListener('keydown',function(e){
    if(e.target&&/INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;
    if(e.altKey||e.ctrlKey||e.metaKey)return;
    var k=e.key;
    if(k==='ArrowRight'||k===' '||k==='PageDown'||k==='Enter'){if(e.target.tagName==='BUTTON'&&k!=='ArrowRight')return;e.preventDefault();next();}
    else if(k==='ArrowLeft'||k==='PageUp'||k==='Backspace'){e.preventDefault();prev();}
    else if(k==='ArrowDown'){e.preventDefault();go(idx+1,0);}else if(k==='ArrowUp'){e.preventDefault();go(idx-1,0);}
    else if(k==='Home'){go(0,0);}else if(k==='End'){go(slides.length-1,steps(slides.length-1));}
    else if(k==='n'||k==='N'||k==='s'||k==='S'){document.body.classList.toggle('notes');fit();}
    else if(k==='b'||k==='B'){go(idx,steps(idx));}
    else if(k==='f'||k==='F'){if(document.fullscreenElement)document.exitFullscreen();else if(document.documentElement.requestFullscreen)document.documentElement.requestFullscreen();}
    else if(k==='?'||k==='h'||k==='H'){document.body.classList.toggle('help');}
    else if(/^[0-9]$/.test(k)){go(k==='0'?9:parseInt(k,10)-1,0);}
  });
  document.getElementById('viewport').addEventListener('click',function(e){
    if(document.body.classList.contains('reader'))return;
    var r=stage.getBoundingClientRect(); if(e.clientX<r.left+r.width*0.25)prev();else next();
  });
  var sx=null;
  document.addEventListener('touchstart',function(e){sx=e.touches[0].clientX;},{passive:true});
  document.addEventListener('touchend',function(e){if(sx===null||document.body.classList.contains('reader'))return;var dx=e.changedTouches[0].clientX-sx;if(Math.abs(dx)>40){dx<0?next():prev();}sx=null;});
  document.getElementById('b-prev').onclick=function(e){e.stopPropagation();prev();};
  document.getElementById('b-next').onclick=function(e){e.stopPropagation();next();};
  document.getElementById('b-notes').onclick=function(e){e.stopPropagation();document.body.classList.toggle('notes');fit();};
  window.addEventListener('resize',fit);
  window.addEventListener('hashchange',fromHash);
  window.addEventListener('beforeprint',function(){slides.forEach(function(s){s.querySelectorAll('.el').forEach(function(el){el.classList.add('shown');});});});
  window.addEventListener('afterprint',apply);
  if(/[?&]static\b/.test(location.search)){document.body.classList.add('reader');}
  window.deck={go:go,next:next,prev:prev,state:function(){return {slide:idx+1,step:step,steps:steps(idx),total:slides.length};}};
  fit(); fromHash();
})();
"""


FONT_FILE = Path(__file__).parent / "fonts" / "Geist-Variable.woff2"  # SIL Open Font License, see fonts/


def _font_face() -> str:
    """Embed Geist so the deck renders identically offline and on machines without Calibri."""
    if not FONT_FILE.exists():
        return ""
    b64 = base64.b64encode(FONT_FILE.read_bytes()).decode("ascii")
    return (
        "@font-face{font-family:Geist;font-style:normal;font-weight:100 900;font-display:block;"
        f"src:url(data:font/woff2;base64,{b64}) format('woff2')}}"
    )


def render_html(spec: DeckSpec, out: Path) -> Path:
    total = len(spec.slides)
    css = (
        CSS.replace("__ACCENT__", T.ACCENT)
        .replace("__NAVY__", T.NAVY)
        .replace("__INK__", T.INK)
        .replace("__G7__", T.GREY_700)
        .replace("__G3__", T.GREY_300)
        .replace("__G2__", T.GREY_200)
        .replace("__G1__", T.GREY_100)
        .replace("__W__", str(STAGE_W))
        .replace("__H__", str(STAGE_H))
        .replace("__FONT__", T.HTML_FONT_STACK)
        .replace("__GOLD__", T.TITLE_ACCENT)
        .replace("__ACCENT_SOFT__", T.ACCENT_SOFT)
        .replace("__FONTFACE__", _font_face())
    )
    js = JS.replace("__W__", str(STAGE_W)).replace("__H__", str(STAGE_H))
    body = "".join(render_slide(s, total) for s in spec.slides)
    meta = esc(json.dumps({"client": spec.client, "slides": total, "warnings": len(spec.warnings)}))
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="generator" content="horizon-rfp-agents deck renderer" data-deck="{meta}">
<title>{esc(spec.client)} - {esc(spec.title)}</title>
<style>{css}</style></head>
<body>
<div id="progress" aria-hidden="true"></div>
<main id="viewport" aria-label="Presentation"><div id="stage">{body}</div></main>
<div id="hud" role="toolbar" aria-label="Deck controls"><button id="b-prev" aria-label="Previous">&#8592;</button>
<button id="b-next" aria-label="Next">&#8594;</button><span id="count" aria-hidden="true"></span>
<button id="b-notes" aria-label="Toggle speaker notes">Notes (N)</button><span>? for keys</span>
<a id="b-story" href="story.html">&#9654; Walkthrough</a></div>
<aside id="notes-panel" aria-label="Speaker notes"><h2>Speaker notes</h2><div class="nt"></div><div class="next"></div></aside>
<div id="help" role="dialog" aria-label="Keyboard shortcuts"><b>Keys</b><br>&#8594; / Space / click: next build<br>
&#8592; / Backspace: back<br>&#8593; &#8595;: previous / next slide<br>B: show all builds<br>N: speaker notes<br>F: full screen<br>
Home / End, 1-9: jump<br>Print (Ctrl+P): one slide per page</div>
<div id="live" class="sr-only" aria-live="polite"></div>
<script>{js}</script>
</body></html>
"""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out
