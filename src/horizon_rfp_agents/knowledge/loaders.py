"""Document loaders: file -> structural blocks (pages, sections, sheets).

Supported: PDF (pypdf, one block per page), DOCX (headings become markdown headings, tables become
pipe rows), XLSX/CSV (schema plus a row sample per sheet: the full data goes to the SQL store, see
``tabular.py``), HTML, MD/TXT, and the evidence pack's cached ``sources/*.txt`` (provenance header
stripped). Uploaded content is treated as data only - nothing is executed.
"""

from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from pathlib import Path

from .chunking import Block

SUPPORTED = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".tsv", ".md", ".markdown", ".txt", ".html", ".htm"}
SAMPLE_ROWS = 50  # rows of each sheet rendered into searchable text; the full table is queried via SQL


class UnsupportedFile(ValueError):
    pass


def load_file(path: Path) -> list[Block]:
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise UnsupportedFile(f"unsupported file type {ext!r} ({path.name}); supported: {sorted(SUPPORTED)}")
    if ext == ".pdf":
        return load_pdf(path)
    if ext == ".docx":
        return load_docx(path)
    if ext in {".xlsx", ".xlsm"}:
        return load_xlsx(path)
    if ext in {".csv", ".tsv"}:
        return load_csv(path)
    if ext in {".html", ".htm"}:
        return [Block(html_to_text(path.read_text(errors="ignore")))]
    return [Block(path.read_text(errors="ignore"))]


def split_source_header(raw: str) -> tuple[dict[str, str], str]:
    """Evidence-pack source files start with ``KEY: value`` lines and a ``=====`` rule. Split them off."""
    m = re.search(r"^={10,}\s*$", raw[:4000], flags=re.M)
    if not m:
        return {}, raw
    head = {}
    for line in raw[: m.start()].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            head[k.strip().upper()] = v.strip()
    return head, raw[m.end() :]


def load_pdf(path: Path) -> list[Block]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    blocks = []
    for i, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception:  # a single broken page must not sink the document
            text = ""
        if text.strip():
            blocks.append(Block(text, f"p. {i}"))
    return blocks


def load_docx(path: Path) -> list[Block]:
    import docx

    d = docx.Document(str(path))
    lines: list[str] = []
    for el in d.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = docx.text.paragraph.Paragraph(el, d)
            txt = p.text.strip()
            if not txt:
                lines.append("")
                continue
            style = (p.style.name or "").lower() if p.style is not None else ""
            m = re.match(r"heading (\d)", style)
            if m or style == "title":
                level = int(m.group(1)) if m else 1
                lines += ["", "#" * min(level, 6) + " " + txt, ""]
            else:
                lines += [txt, ""]
        elif tag == "tbl":
            t = docx.table.Table(el, d)
            for row in t.rows:
                lines.append(" | ".join(c.text.strip() for c in row.cells))
            lines.append("")
    return [Block("\n".join(lines))]


def _rows_block(name: str, rows: list[list[object]], total_rows: int) -> Block:
    if not rows:
        return Block("", name)
    header = [str(c) if c is not None else f"col{i + 1}" for i, c in enumerate(rows[0])]
    body = rows[1 : SAMPLE_ROWS + 1]
    lines = [f"Table {name}: columns {', '.join(header)}; {total_rows} rows (sample below)", ""]
    for r in body:
        cells = [f"{h}: {v}" for h, v in zip(header, r, strict=False) if v not in (None, "")]
        lines.append("; ".join(cells))
    return Block("\n".join(lines), f"sheet {name}")


def load_xlsx(path: Path) -> list[Block]:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    blocks = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True, max_row=SAMPLE_ROWS + 1)]
        total = max((ws.max_row or len(rows)) - 1, 0)
        blocks.append(_rows_block(ws.title, rows, total))
    wb.close()
    return blocks


def load_csv(path: Path) -> list[Block]:
    raw = path.read_text(errors="ignore")
    delim = "\t" if path.suffix.lower() == ".tsv" else (csv.Sniffer().sniff(raw[:4096]).delimiter if raw else ",")
    rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
    return [_rows_block(path.stem, rows[: SAMPLE_ROWS + 1], max(len(rows) - 1, 0))]


class _Text(HTMLParser):
    SKIP = frozenset({"script", "style", "noscript", "svg", "head"})
    BLOCK = frozenset({"p", "div", "br", "li", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "table"})

    def __init__(self):
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n\n")
            if tag in {"h1", "h2", "h3"}:
                self.out.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return "".join(p.out)
