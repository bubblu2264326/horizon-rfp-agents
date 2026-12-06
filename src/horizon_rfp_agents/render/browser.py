"""Headless Chromium helpers: per-slide PNG screenshots and in-browser layout checks of ``deck.html``.

Uses Playwright when installed (dev dependency) and a system Chrome/Chromium if Playwright's own browser has
not been downloaded. Everything here is optional: callers get ``None`` when no browser is available.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")

# Runs inside the page: every text-bearing element whose content is clipped, plus elements outside the stage.
LAYOUT_JS = r"""
() => {
  const out = [];
  const W = 1600, H = 900;
  const fsv = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--fs')) || 1;
  const minPx = 8 * 120 / 72 * fsv - 0.3;
  document.querySelectorAll('.slide').forEach((s) => {
    const sid = s.id;
    s.querySelectorAll('.el').forEach((el) => {
      const kind = el.dataset.kind, role = el.dataset.role;
      const l = parseFloat(el.style.left), t = parseFloat(el.style.top);
      const w = parseFloat(el.style.width), h = parseFloat(el.style.height);
      if (l < -1 || t < -1 || l + w > W + 1 || t + h > H + 1) out.push({slide: sid, id: el.id, role, check: 'bounds', detail: `${l},${t},${w},${h}`});
      if (['text', 'bullets', 'table', 'tiles'].includes(kind)) {
        const over = el.scrollHeight - el.clientHeight, overW = el.scrollWidth - el.clientWidth;
        if (over > 2 || overW > 2) out.push({slide: sid, id: el.id, role, check: 'overflow', detail: `+${over}px tall, +${overW}px wide`});
        el.querySelectorAll('.tile,.v,.l,li,span').forEach((c) => {
          if (c.scrollHeight - c.clientHeight > 2 && getComputedStyle(c).overflow === 'hidden')
            out.push({slide: sid, id: el.id, role, check: 'overflow', detail: 'child clipped'});
        });
      }
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (fs && fs < minPx) out.push({slide: sid, id: el.id, role, check: 'font', detail: `${fs.toFixed(1)}px`});
    });
  });
  return out;
}
"""


def find_chrome() -> str | None:
    env = os.environ.get("HORIZON_CHROME")
    if env and Path(env).exists():
        return env
    for c in _CANDIDATES:
        p = shutil.which(c)
        if p:
            return p
    return None


def _launch(pw):
    try:
        return pw.chromium.launch()
    except Exception:
        exe = find_chrome()
        if not exe:
            raise
        return pw.chromium.launch(executable_path=exe)


def available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def screenshot_slides(
    html: Path, out_dir: Path, scale: float = 0.75, slides: list[int] | None = None, built: bool = True
) -> list[Path] | None:
    """PNG per slide (fully built by default). Returns the paths, or None without a browser."""
    if not available():
        return None
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    try:
        with sync_playwright() as pw:
            browser = _launch(pw)
            page = browser.new_page(
                viewport={"width": 1600, "height": 900}, device_scale_factor=scale, reduced_motion="reduce"
            )
            page.goto(Path(html).resolve().as_uri())
            n = page.evaluate("window.deck.state().total")
            for i in slides or range(1, n + 1):
                page.evaluate(f"window.deck.go({i - 1}, {99 if built else 0})")
                page.wait_for_timeout(120)
                p = out_dir / f"slide-{i:02d}.png"
                page.screenshot(path=str(p))
                paths.append(p)
            browser.close()
    except Exception as e:  # no usable browser: screenshots are optional
        print(f"[deck] screenshots skipped: {e}")
        return None
    return paths


def layout_issues(html: Path) -> list[dict[str, Any]] | None:
    """Run the in-browser overflow / bounds / font check on every slide, fully built."""
    if not available():
        return None
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as pw:
            browser = _launch(pw)
            page = browser.new_page(viewport={"width": 1600, "height": 900}, reduced_motion="reduce")
            page.goto(Path(html).resolve().as_uri())
            page.evaluate("document.querySelectorAll('.el').forEach(e => e.classList.add('shown'))")
            issues = page.evaluate(LAYOUT_JS)
            browser.close()
            return issues
    except Exception as e:
        print(f"[deck] browser layout check skipped: {e}")
        return None
