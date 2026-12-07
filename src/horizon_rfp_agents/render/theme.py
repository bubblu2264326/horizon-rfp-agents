"""One visual system for both renderers: palette, slide geometry (inches) and a text-metrics estimate.

Grey-first palette with a single highlight colour (Knaflic): data starts grey and only the element that
carries the slide's message is drawn in the accent. Navy is the "ink" for titles and structure, not data.

Geometry is defined once in inches on a 13.333 x 7.5 in (16:9) canvas. The PPTX renderer uses it directly
(EMU), the HTML renderer multiplies by ``PX_PER_IN`` so the two outputs share the same layout.
"""

from __future__ import annotations

import math
import re

# ----------------------------------------------------------------------------- palette (hex, no '#')
NAVY = "0B1630"  # ink: titles, structure (deep midnight)
INK = "1E2433"  # body text
ACCENT = "2557D6"  # the one highlight colour (royal blue, AA on white)
ACCENT_SOFT = "EAF0FD"  # accent tint for hotspot backgrounds
GREY_900 = "334155"
GREY_700 = "5B6577"  # secondary data / captions (AA on white and on GREY_100)
GREY_500 = "8A94A6"  # neutral data
GREY_300 = "CBD2DC"  # de-emphasised data, gaps
GREY_200 = "E2E7EE"  # rules, gridlines
GREY_100 = "F4F6F9"  # panels
WHITE = "FFFFFF"
NAVY_SOFT = "13244A"  # title-slide panel
TITLE_ACCENT = "E8B65A"  # gold on midnight (AA)
MUTED_ON_NAVY = "A9B4C7"

FONT = "Calibri"  # PowerPoint: a font every Office install has
# HTML: Geist (SIL OFL) is embedded in deck.html, so the deck looks the same on every machine.
HTML_FONT_STACK = "Geist, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"

# ----------------------------------------------------------------------------- geometry (inches)
SLIDE_W, SLIDE_H = 13.333, 7.5
PX_PER_IN = 120  # HTML stage = 1600 x 900 px
MARGIN = 0.5
GUTTER = 0.43
COL_W = (SLIDE_W - 2 * MARGIN - GUTTER) / 2  # 5.95
TITLE_Y, TITLE_H = 0.42, 0.95
CONTENT_Y = 1.45
CONTENT_BOTTOM = 6.02
TAKEAWAY_Y, TAKEAWAY_H = 6.1, 0.5
FOOTER_Y = 6.66

MIN_FONT_PT = 8.0
MAX_BUILD_STEPS = 5  # one build per claim; >5 clicks per slide loses the room


def lx() -> float:
    return MARGIN


def rx() -> float:
    return MARGIN + COL_W + GUTTER


# ----------------------------------------------------------------------------- text metrics
# Average advance width as a fraction of the em, for Calibri-like fonts. Conservative (slightly wide) so the
# layout engine and the QA check err towards "doesn't fit". Bold runs are ~6% wider.
AVG_CHAR_EM = 0.50
BOLD_FACTOR = 1.06
LINE_SPACING = 1.2
_WIDE = re.compile(r"[　-〿一-鿿가-힯]")
_NARROW = re.compile(r"[iljtf.,;:'|!\s]")
_CAPS = re.compile(r"[A-Z0-9MW%$@&]")


def text_width_in(text: str, size_pt: float, bold: bool = False) -> float:
    """Estimated rendered width of a single line, in inches."""
    em = 0.0
    for ch in text:
        if _WIDE.match(ch):
            em += 1.0
        elif _NARROW.match(ch):
            em += 0.30
        elif _CAPS.match(ch):
            em += 0.62
        else:
            em += AVG_CHAR_EM
    return em * size_pt / 72 * (BOLD_FACTOR if bold else 1.0)


def wrap_lines(text: str, size_pt: float, width_in: float, bold: bool = False) -> int:
    """Number of wrapped lines a paragraph needs at ``width_in`` (greedy word wrap)."""
    if width_in <= 0:
        return 10**6
    lines, cur = 1, 0.0
    space = text_width_in(" ", size_pt, bold)
    for word in text.split():
        w = text_width_in(word, size_pt, bold)
        if cur == 0:
            cur = w
            lines += max(0, math.ceil(w / width_in) - 1)
        elif cur + space + w <= width_in:
            cur += space + w
        else:
            lines += 1
            cur = w
    return lines


def text_height_in(
    paragraphs: list[str], size_pt: float, width_in: float, bold: bool = False, space_after_pt: float = 0.0
) -> float:
    """Estimated height of a stack of paragraphs, in inches."""
    total_pt = 0.0
    for p in paragraphs:
        total_pt += wrap_lines(p, size_pt, width_in, bold) * size_pt * LINE_SPACING + space_after_pt
    return total_pt / 72


# ----------------------------------------------------------------------------- process-flow geometry
FLOW_ARROW = 0.5  # gap between stage boxes (holds the arrow)
FLOW_STAGE_H = 0.64
FLOW_PAIN_W = 1.62
FLOW_PAIN_GAP = 0.08


def flow_layout(w: float, n: int, pains_at: list[float]) -> tuple[float, list[float], list[float]]:
    """(stage width, stage left offsets, pain-callout left offsets) inside a box of width ``w``.

    Callouts are placed at their stage position and pushed apart so they never overlap or leave the box.
    """
    sw = (w - FLOW_ARROW * (n - 1)) / n
    lefts = [i * (sw + FLOW_ARROW) for i in range(n)]
    centre = lambda at: at * (sw + FLOW_ARROW) + sw / 2
    order = sorted(range(len(pains_at)), key=lambda i: pains_at[i])
    xs = [0.0] * len(pains_at)
    prev_end = -1e9
    for i in order:
        x = max(centre(pains_at[i]) - FLOW_PAIN_W / 2, prev_end + FLOW_PAIN_GAP, 0.0)
        xs[i] = x
        prev_end = x + FLOW_PAIN_W
    over = prev_end - w
    if over > 0:  # shift the crowded tail back left, keeping order and spacing
        prev_start = w + FLOW_PAIN_GAP
        for i in reversed(order):
            xs[i] = min(xs[i], prev_start - FLOW_PAIN_GAP - FLOW_PAIN_W)
            prev_start = xs[i]
    return sw, lefts, xs


# ----------------------------------------------------------------------------- contrast (WCAG 2.x)
def _lin(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def fmt_val(v: float, d: dict) -> str:
    """Chart value label, e.g. "$2.9M" / "−$2.0M", from a chart spec's prefix/suffix/decimals."""
    dec = d.get("decimals", 1)
    sign = "\u2212" if v < 0 else ""
    return f"{sign}{d.get('value_prefix', '')}{abs(v):,.{dec}f}{d.get('value_suffix', '')}"


def tile_value_size(value: str, tile_w_in: float) -> float:
    """Largest of 24/18/15/13 pt at which a tile's headline value fits on one line."""
    for size in (24.0, 18.0, 15.0, 13.0):
        if text_width_in(value, size, True) <= tile_w_in - 0.3:
            return size
    return 13.0
