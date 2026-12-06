"""Run-to-run stability: run the same brief N times, vote across runs and report a stability score.

No published study measures the stability of strategic recommendations across runs (academic_research.md
s.5), so we measure it ourselves, on the things a CEO would notice changing:

    levers    - the lever set and its order (order-aware: category sequence + name overlap)
    verdicts  - the realism verdict per KPI, and the verdict each slide states
    numbers   - the figures on the slides ({fact_key: display} pairs)
    headline  - the governing thought (token-sequence similarity)

Each component is the mean pairwise agreement across runs (1.0 = identical); the score is their mean.
A majority vote across runs is reported for levers and verdicts (self-consistency over decisions).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from typing import Any

from ..facts import PLACEHOLDER

WEIGHTS = {"levers": 0.25, "verdicts": 0.25, "numbers": 0.25, "headline": 0.25}


def snapshot_from_state(st: dict[str, Any]) -> dict[str, Any]:
    facts = st["facts"]
    locks = st.get("locks")
    numbers: dict[str, str] = {}
    titles = []
    for s in st["slides"]:
        c = s.content
        if not c:
            continue
        titles.append(c.title)
        texts = [c.title, c.takeaway, *c.right.bullets, *(c.left.bullets if c.left else [])]
        for t in texts:
            for k in PLACEHOLDER.findall(t):
                if k in facts:
                    numbers[k] = facts[k].display
    return {
        "levers": [lv.model_dump() for lv in locks.levers] if locks else [],
        "verdicts": {k.kpi_id: k.verdict for k in st["kpis"]},
        "numbers": numbers,
        "headline": (locks.governing_thought if locks else "") or st["ghost"].governing_thought,
        "titles": titles,
        "gates": {g.gate: g.passed for g in st["gates_history"][st.get("kept_round", st["round"]) - 1]},
    }


def snapshot_from_run(run_dir: Path) -> dict[str, Any]:
    """Rebuild a snapshot from a finished run folder (locks.json, slides.json, facts.json, manifest.json)."""
    slides = json.loads((run_dir / "slides.json").read_text())
    locks = json.loads((run_dir / "locks.json").read_text()) if (run_dir / "locks.json").exists() else {}
    man = json.loads((run_dir / "manifest.json").read_text())
    numbers: dict[str, str] = {}
    for s in slides:
        for f in s.get("facts", []):
            numbers[f["key"]] = f["display"]
    q = json.loads((run_dir / "quality.json").read_text()) if (run_dir / "quality.json").exists() else {}
    return {
        "levers": locks.get("levers", []),
        "verdicts": locks.get("verdicts") or q.get("verdicts", {}),
        "numbers": numbers,
        "headline": locks.get("governing_thought") or q.get("governing_thought", ""),
        "titles": [s["title"] for s in slides],
        "gates": man.get("final_gates", {}),
    }


def _tokens(t: str) -> list[str]:
    return re.findall(r"[a-z0-9$%.{}_-]+", (t or "").lower())


def headline_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, _tokens(a), _tokens(b)).ratio()


def lever_agreement(a: list[dict], b: list[dict]) -> float:
    if not a and not b:
        return 1.0
    cats_a, cats_b = [x["category"] for x in a], [x["category"] for x in b]
    order = SequenceMatcher(None, cats_a, cats_b).ratio()
    na, nb = {x["name"].lower() for x in a}, {x["name"].lower() for x in b}
    ids_a, ids_b = {x["id"] for x in a}, {x["id"] for x in b}
    names = max(
        len(na & nb) / len(na | nb) if na | nb else 1.0,
        len(ids_a & ids_b) / len(ids_a | ids_b) if ids_a | ids_b else 1.0,
    )
    return 0.5 * order + 0.5 * names


def dict_agreement(a: dict, b: dict) -> float:
    keys = set(a) | set(b)
    if not keys:
        return 1.0
    return sum(1 for k in keys if a.get(k) == b.get(k)) / len(keys)


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 1.0


def stability_score(snaps: list[dict[str, Any]]) -> dict[str, Any]:
    pairs = list(combinations(range(len(snaps)), 2))
    comp = {
        "levers": _mean([lever_agreement(snaps[i]["levers"], snaps[j]["levers"]) for i, j in pairs]),
        "verdicts": _mean([dict_agreement(snaps[i]["verdicts"], snaps[j]["verdicts"]) for i, j in pairs]),
        "numbers": _mean([dict_agreement(snaps[i]["numbers"], snaps[j]["numbers"]) for i, j in pairs]),
        "headline": _mean([headline_similarity(snaps[i]["headline"], snaps[j]["headline"]) for i, j in pairs]),
    }
    extra = {
        "titles": _mean(
            [
                _mean([headline_similarity(a, b) for a, b in zip(snaps[i]["titles"], snaps[j]["titles"], strict=False)])
                for i, j in pairs
            ]
        ),
        "gates": _mean([dict_agreement(snaps[i]["gates"], snaps[j]["gates"]) for i, j in pairs]),
    }
    score = sum(WEIGHTS[k] * v for k, v in comp.items())
    lever_votes = Counter(tuple(x["category"] for x in s["levers"]) for s in snaps)
    verdict_votes: dict[str, str] = {}
    for kid in sorted({k for s in snaps for k in s["verdicts"]}):
        verdict_votes[kid] = Counter(s["verdicts"].get(kid) for s in snaps).most_common(1)[0][0]
    return {
        "runs": len(snaps),
        "score": round(score, 4),
        "components": {k: round(v, 4) for k, v in comp.items()},
        "secondary": {k: round(v, 4) for k, v in extra.items()},
        "weights": WEIGHTS,
        "majority": {
            "lever_categories": list(lever_votes.most_common(1)[0][0]) if lever_votes else [],
            "lever_agreement": round(lever_votes.most_common(1)[0][1] / len(snaps), 4) if snaps else 1.0,
            "verdicts": verdict_votes,
        },
    }


def write_into_manifests(run_dirs: list[Path], result: dict[str, Any]) -> None:
    for d in run_dirs:
        m = d / "manifest.json"
        if m.exists():
            man = json.loads(m.read_text())
            man["stability"] = {**result, "compared_runs": [x.name for x in run_dirs]}
            m.write_text(json.dumps(man, indent=1, default=str))
