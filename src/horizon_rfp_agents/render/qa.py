"""Visual QA for the rendered deck: code checks the renderer cannot talk its way out of.

PPTX checks (python-pptx geometry + font-metric estimates, no rendering engine needed):
  bounds     shape outside the 13.333 x 7.5 in slide
  overflow   estimated wrapped text height > text box height (error > 30% over, warning > 12%)
  overlap    two text-bearing shapes overlap by > 0.05 sq in
  font       any run below 8 pt
  contrast   WCAG 2.x ratio of text colour vs the fill behind it (4.5:1 body, 3:1 large text)
  density    too many shapes / words / build steps on one slide
  native     every chart is a native chart part (c:chart), not a picture
  timing     the p:timing build XML passes the structural checks in pptx_anim.validate_timing
Browser checks (optional, headless Chromium): real overflow / bounds / font size of the HTML deck.
Vision review (optional): a ``VisionReviewer`` gets each slide PNG plus context; a deterministic fake is
used offline and in tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from pptx import Presentation
from pptx.util import Emu
from pydantic import BaseModel

from . import theme as T
from .pptx_anim import validate_timing
from .spec import DeckSpec

MAX_SHAPES = 90  # leaf shapes per slide
MAX_WORDS = 320  # words per slide, footers and tables excluded (G9 allows 2 x 5 bullets x 30 words)
EMU_IN = 914400


class Issue(BaseModel):
    slide: str
    severity: str  # error | warning
    check: str
    element: str = ""
    detail: str = ""


# ----------------------------------------------------------------------------- vision hook
class VisionFinding(BaseModel):
    slide_id: str
    severity: str = "minor"  # blocker | major | minor
    problem: str
    fix: str = ""


class VisionReviewer(Protocol):
    """Interface the QA agent implements with a multimodal model (e.g. a vision-capable judge)."""

    def review(self, slide_id: str, png: bytes, context: dict[str, Any]) -> list[VisionFinding]: ...


VISION_RUBRIC = (
    "You review one consulting slide image. Check: (1) the action title states the so-what and the exhibit "
    "proves it; (2) one message, one exhibit; (3) grey-first, a single highlight colour on what matters; "
    "(4) nothing clipped, overlapping or unreadable at the back of the room; (5) direct labels, no legend "
    "hunting, zero baselines; (6) a source line is present. Return findings with severity and a concrete fix."
)


class FakeVisionReviewer:
    """Offline stand-in: deterministic findings from the context, so the hook can be tested without a model."""

    def __init__(self, flag_slides: set[str] | None = None):
        self.flag = flag_slides or set()
        self.calls: list[str] = []

    def review(self, slide_id: str, png: bytes, context: dict[str, Any]) -> list[VisionFinding]:
        self.calls.append(slide_id)
        out = []
        if not png.startswith(b"\x89PNG"):
            out.append(VisionFinding(slide_id=slide_id, severity="major", problem="image is not a PNG"))
        if slide_id in self.flag:
            out.append(
                VisionFinding(slide_id=slide_id, severity="minor", problem="flagged by fake reviewer", fix="none")
            )
        return out


def vision_review(spec: DeckSpec, pngs: list[Path], reviewer: VisionReviewer) -> list[VisionFinding]:
    findings: list[VisionFinding] = []
    for s, p in zip(spec.slides, pngs, strict=False):
        ctx = {
            "title": s.title,
            "section": s.section,
            "visual": s.visual,
            "takeaway": next((e.data.get("text", "") for e in s.elements if e.role == "takeaway"), ""),
            "rubric": VISION_RUBRIC,
        }
        findings += reviewer.review(s.id, Path(p).read_bytes(), ctx)
    return findings


# ----------------------------------------------------------------------------- PPTX geometry checks
def _leaves(shapes, depth=0):
    for sh in shapes:
        if sh.shape_type is not None and sh.shape_type == 6:  # MSO_SHAPE_TYPE.GROUP
            yield from _leaves(sh.shapes, depth + 1)
        else:
            yield sh


def _box(sh) -> tuple[float, float, float, float]:
    return (
        Emu(sh.left or 0) / EMU_IN,
        Emu(sh.top or 0) / EMU_IN,
        Emu(sh.width or 0) / EMU_IN,
        Emu(sh.height or 0) / EMU_IN,
    )


def _fill_hex(sh) -> str | None:
    try:
        if sh.fill.type == 1:  # MSO_FILL.SOLID
            return str(sh.fill.fore_color.rgb)
    except (AttributeError, TypeError, ValueError):
        return None
    return None


def _paragraphs(tf) -> list[tuple[str, float, bool, str | None]]:
    out = []
    for p in tf.paragraphs:
        text = "".join(r.text for r in p.runs)
        sizes = [r.font.size.pt for r in p.runs if r.font.size] or [18.0]
        bold = any(r.font.bold for r in p.runs)
        col = None
        for r in p.runs:
            try:
                if r.font.color and r.font.color.type is not None:
                    col = str(r.font.color.rgb)
                    if r.text.strip() and len(r.text.strip()) > 1:
                        break
            except AttributeError:
                pass
        out.append((text, max(sizes), bold, col))
    return out


def _overlap(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    w = min(ax + aw, bx + bw) - max(ax, bx)
    h = min(ay + ah, by + bh) - max(ay, by)
    return w * h if w > 0 and h > 0 else 0.0


def check_pptx(pptx: Path, spec: DeckSpec | None = None) -> dict[str, Any]:
    prs = Presentation(str(pptx))
    sw, shh = prs.slide_width / EMU_IN, prs.slide_height / EMU_IN
    issues: list[Issue] = []
    slides_out = []
    ids = [s.id for s in spec.slides] if spec else [f"S{i:02d}" for i in range(1, len(prs.slides) + 1)]
    dark = {s.id for s in spec.slides if s.kind == "title"} if spec else set()
    for sid, slide in zip(ids, prs.slides, strict=False):
        leaves = list(_leaves(slide.shapes))
        bg = T.NAVY if sid in dark else T.WHITE
        fills: list[tuple[tuple, str]] = []  # (box, colour) in z-order
        texts: list[tuple[str, tuple]] = []
        charts, words, min_font = 0, 0, 99.0
        for sh in leaves:
            box = _box(sh)
            x, y, w, h = box
            name = sh.name
            if x < -0.02 or y < -0.02 or x + w > sw + 0.02 or y + h > shh + 0.02:
                issues.append(Issue(slide=sid, severity="error", check="bounds", element=name, detail=f"{box}"))
            if getattr(sh, "has_chart", False) and sh.has_chart:
                charts += 1
                cfont = sh.chart.font.size.pt if sh.chart.font.size else 10.0
                min_font = min(min_font, cfont)
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                issues += _check_table(sid, sh)
                continue
            fill = _fill_hex(sh)
            if sh.has_text_frame and sh.text_frame.text.strip():
                tf = sh.text_frame
                paras = _paragraphs(tf)
                ml = (tf.margin_left or 0) / EMU_IN + (tf.margin_right or 0) / EMU_IN
                mt = (tf.margin_top or 0) / EMU_IN + (tf.margin_bottom or 0) / EMU_IN
                need = sum(
                    T.wrap_lines(t, s, w - ml, b) * s * T.LINE_SPACING / 72 + _space_after(tf, i)
                    for i, (t, s, b, _) in enumerate(paras)
                )
                avail = h - mt
                if need > avail * 1.3 + 0.02:
                    sev = "error"
                elif need > avail * 1.12 + 0.02:
                    sev = "warning"
                else:
                    sev = None
                if sev:
                    issues.append(
                        Issue(
                            slide=sid,
                            severity=sev,
                            check="overflow",
                            element=name,
                            detail=f"needs {need:.2f}in, has {avail:.2f}in",
                        )
                    )
                for t, s, b, col in paras:
                    if not t.strip():
                        continue
                    min_font = min(min_font, s)
                    if s < T.MIN_FONT_PT - 0.01:
                        issues.append(Issue(slide=sid, severity="error", check="font", element=name, detail=f"{s}pt"))
                    behind = fill or _behind(fills, box) or bg
                    if col:
                        ratio = T.contrast_ratio(col, behind)
                        large = s >= 18 or (b and s >= 14)
                        if ratio < (3.0 if large else 4.5):
                            issues.append(
                                Issue(
                                    slide=sid,
                                    severity="error",
                                    check="contrast",
                                    element=name,
                                    detail=f"{col} on {behind}: {ratio:.2f}:1",
                                )
                            )
                if "footer" not in name and "page" not in name:
                    words += len(tf.text.split())
                texts.append((name, box))
            if fill:
                fills.append((box, fill))
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                ov = _overlap(texts[i][1], texts[j][1])
                if ov > 0.05:
                    issues.append(
                        Issue(
                            slide=sid,
                            severity="warning",
                            check="overlap",
                            element=f"{texts[i][0]} x {texts[j][0]}",
                            detail=f"{ov:.2f} sq in",
                        )
                    )
        if len(leaves) > MAX_SHAPES:
            issues.append(Issue(slide=sid, severity="warning", check="density", detail=f"{len(leaves)} shapes"))
        if words > MAX_WORDS:
            issues.append(Issue(slide=sid, severity="warning", check="density", detail=f"{words} words"))
        for prob in validate_timing(slide._element):
            issues.append(Issue(slide=sid, severity="error", check="timing", detail=prob))
        timing = slide._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}timing")
        clicks = 0
        if timing is not None:
            clicks = sum(
                1
                for c in timing.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}cTn")
                if c.get("nodeType") == "clickEffect"
            )
        if clicks > T.MAX_BUILD_STEPS:
            issues.append(Issue(slide=sid, severity="warning", check="density", detail=f"{clicks} build steps"))
        pics = sum(1 for sh in leaves if sh.shape_type == 13)  # PICTURE
        if pics:
            issues.append(
                Issue(
                    slide=sid, severity="warning", check="native", detail=f"{pics} picture(s) - charts must be native"
                )
            )
        slides_out.append(
            {
                "id": sid,
                "shapes": len(leaves),
                "charts": charts,
                "words": words,
                "builds": clicks,
                "min_font_pt": None if min_font == 99.0 else min_font,
            }
        )
    return {"slides": slides_out, "issues": [i.model_dump() for i in issues]}


def _space_after(tf, i: int) -> float:
    try:
        sa = tf.paragraphs[i].space_after
        return sa.pt / 72 if sa is not None else 0.0
    except (AttributeError, IndexError):
        return 0.0


def _behind(fills, box) -> str | None:
    """Colour of the topmost filled shape covering at least half of the text box (thin rules don't count)."""
    area = max(box[2] * box[3], 1e-6)
    for fbox, col in reversed(fills):
        if _overlap(box, fbox) >= 0.5 * area:
            return col
    return None


def _check_table(sid: str, gf) -> list[Issue]:
    """Rows grow to fit text in PowerPoint; flag tables whose estimated height exceeds the allotted frame."""
    t = gf.table
    widths = [c.width / EMU_IN for c in t.columns]
    total = 0.0
    out = []
    for row in t.rows:
        rh = row.height / EMU_IN
        need = rh
        for j, cell in enumerate(row.cells):
            for p in cell.text_frame.paragraphs:
                size = max([r.font.size.pt for r in p.runs if r.font.size] or [10.0])
                if size < T.MIN_FONT_PT - 0.01:
                    out.append(
                        Issue(slide=sid, severity="error", check="font", element=gf.name, detail=f"{size}pt in table")
                    )
            text = cell.text
            size = max([r.font.size.pt for p in cell.text_frame.paragraphs for r in p.runs if r.font.size] or [10.0])
            lines = T.wrap_lines(text, size, widths[j] - 0.1) if text.strip() else 1
            need = max(need, lines * size * T.LINE_SPACING / 72 + 0.06)
        total += need
    frame = gf.height / EMU_IN
    if total > frame * 1.12 + 0.05:
        out.append(
            Issue(
                slide=sid,
                severity="warning",
                check="overflow",
                element=gf.name,
                detail=f"table needs ~{total:.2f}in, frame {frame:.2f}in",
            )
        )
    return out


# ----------------------------------------------------------------------------- spec / parity checks
def check_html(spec: DeckSpec, html: Path) -> list[Issue]:
    import re

    doc = Path(html).read_text(encoding="utf-8")
    out = []
    for s in spec.slides:
        if f'id="{s.id}"' not in doc:
            out.append(Issue(slide=s.id, severity="error", check="parity", detail="slide missing from deck.html"))
    urls = re.findall(r"""(?:src|href)\s*=\s*["']?(https?:)?//""", doc) + re.findall(r"url\(\s*['\"]?https?://", doc)
    if urls or "@import" in doc:
        out.append(
            Issue(slide="DECK", severity="error", check="offline", detail="deck.html references an external URL")
        )
    return out


def run_qa(
    spec: DeckSpec,
    pptx: Path,
    html: Path | None = None,
    png_dir: Path | None = None,
    browser: bool | None = None,
    reviewer: VisionReviewer | None = None,
) -> dict[str, Any]:
    """Run every available check and return a JSON-serialisable report (``passed`` = no errors)."""
    rep = check_pptx(pptx, spec)
    issues = rep["issues"]
    issues += [
        {"slide": "DECK", "severity": "warning", "check": "spec", "element": "", "detail": w} for w in spec.warnings
    ]
    if html is not None:
        issues += [i.model_dump() for i in check_html(spec, html)]
    shots: list[Path] | None = None
    browser = (png_dir is not None) if browser is None else browser
    browser_ran = False
    if html is not None and browser:
        from .browser import layout_issues, screenshot_slides

        found = layout_issues(html)
        if found is not None:
            browser_ran = True
            for f in found:
                issues.append(
                    {
                        "slide": f["slide"],
                        "severity": "warning",
                        "check": f"html-{f['check']}",
                        "element": f["id"],
                        "detail": f["detail"],
                    }
                )
        if png_dir is not None:
            shots = screenshot_slides(html, png_dir)
    findings = []
    if reviewer is not None and shots:
        findings = [f.model_dump() for f in vision_review(spec, shots, reviewer)]
    errors = [i for i in issues if i["severity"] == "error"]
    return {
        "passed": not errors,
        "errors": len(errors),
        "warnings": len(issues) - len(errors),
        "slides": rep["slides"],
        "issues": issues,
        "browser_checks": browser_ran,
        "screenshots": [str(p) for p in shots] if shots else [],
        "vision": findings,
    }
