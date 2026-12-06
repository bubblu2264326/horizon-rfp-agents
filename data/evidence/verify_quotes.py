"""Verify the evidence pack: every quote must be a verbatim substring of its cached source.

Usage (from the project root):  uv run python data/evidence/verify_quotes.py
Exit code 0 = all items pass; 1 = at least one failure.

Normalisation applied identically to quote and source text before matching:
  1. curly single quotes / primes  (U+2018 U+2019 U+201A U+201B U+2032)  -> '
  2. curly double quotes            (U+201C U+201D U+201E U+201F U+2033)  -> "
  3. hyphen/dash variants           (U+2010-U+2015, U+2212 minus)         -> -
  4. NBSP -> space; soft hyphen, zero-width space and BOM removed
  5. every run of whitespace (spaces, tabs, newlines, form feeds) -> one space; strip ends
Matching is case-sensitive. Nothing else (no Unicode folding, no punctuation removal).
Pure stdlib + PyYAML.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PACK = HERE / "evidence.yaml"

KEYS = ["id", "claim", "metric", "value", "unit", "low", "high", "year", "geography", "publisher",
        "title", "url", "source_type", "reliability", "quote", "source_file", "topics", "notes"]
SOURCE_TYPES = {"academic", "industry_body", "government", "company_report", "analyst", "vendor", "media"}
RELIABILITY = {"A", "B", "C", "D"}
TOPICS = {"margin", "waste", "osa", "lost_sales", "root_cause", "inventory", "forecasting", "replenishment",
          "supplier", "pricing_promo", "assortment", "markdown", "data_ai", "cost", "market", "shrink",
          "seasonality", "cold_chain", "labour"}
MIN_WORDS, MAX_WORDS = 10, 40

_TRANS = {ord(c): "'" for c in "‘’‚‛′"}
_TRANS.update({ord(c): '"' for c in "“”„‟″"})
_TRANS.update({ord(c): "-" for c in "‐‑‒–—―−"})
_TRANS.update({ord(" "): " ", ord("­"): None, ord("​"): None, ord("﻿"): None})


def normalise(s: str) -> str:
    return re.sub(r"\s+", " ", s.translate(_TRANS)).strip()


def is_num_or_none(v) -> bool:
    return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))


def check_item(it: dict, cache: dict) -> list[str]:
    errs = []
    if list(it.keys()) != KEYS:
        missing, extra = set(KEYS) - set(it), set(it) - set(KEYS)
        errs.append(f"keys mismatch (missing={sorted(missing)}, extra={sorted(extra)})" if (missing or extra)
                    else "keys out of order")
    for k in ("value", "low", "high"):
        if not is_num_or_none(it.get(k)):
            errs.append(f"{k} must be a number or null")
    if not isinstance(it.get("year"), int):
        errs.append("year must be int")
    if it.get("source_type") not in SOURCE_TYPES:
        errs.append(f"bad source_type {it.get('source_type')!r}")
    if it.get("reliability") not in RELIABILITY:
        errs.append(f"bad reliability {it.get('reliability')!r}")
    topics = it.get("topics") or []
    if not topics or not set(topics) <= TOPICS:
        errs.append(f"bad topics {topics}")
    quote = it.get("quote") or ""
    n_words = len(normalise(quote).split())
    if not MIN_WORDS <= n_words <= MAX_WORDS:
        errs.append(f"quote has {n_words} words (allowed {MIN_WORDS}-{MAX_WORDS})")
    exp = f"sources/{it.get('id')}.txt"
    if it.get("source_file") != exp:
        errs.append(f"source_file should be {exp}")
    path = HERE / str(it.get("source_file"))
    if not path.is_file():
        errs.append(f"missing source file {path}")
        return errs
    if path not in cache:
        cache[path] = normalise(path.read_text(encoding="utf-8"))
    if normalise(quote) not in cache[path]:
        errs.append("QUOTE NOT FOUND in source text")
    return errs


def main() -> int:
    items = yaml.safe_load(PACK.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        print("evidence.yaml must be a YAML list")
        return 1
    cache: dict = {}
    ids = [it.get("id") for it in items]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        print(f"FAIL duplicate ids: {dupes}")
    failed = 0
    for it in items:
        errs = check_item(it, cache)
        if errs:
            failed += 1
            print(f"FAIL {it.get('id')}: " + "; ".join(errs))
        else:
            print(f"ok   {it['id']}")
    print(f"\n{len(items) - failed}/{len(items)} items passed")
    return 1 if (failed or dupes) else 0


if __name__ == "__main__":
    sys.exit(main())
