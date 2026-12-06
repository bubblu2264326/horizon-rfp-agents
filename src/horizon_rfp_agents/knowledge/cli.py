"""``horizon kb ...`` sub-commands.

horizon kb ingest [--path FILE_OR_DIR ...] [--collection client] [--no-evidence]
horizon kb search "query" [-k 8] [--geography UK] [--min-reliability B] [--source-type academic]
                  [--topic osa] [--year-min 2020] [--collection evidence] [--mode hybrid|bm25|dense]
                  [--rerank] [--json]
horizon kb graph [--run latest|<run dir>] [--export DIR] [--impact C-01] [--evidence-for L1] [--gaps]
horizon kb methods [--category storyline] [--applies-to kpi] [--check code] [--cases] [--json]
horizon kb sql "SELECT ..." | horizon kb load-table FILE [--table NAME] | horizon kb tables
horizon kb eval [--mode hybrid] [--rerank] | horizon kb stats
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _kb():
    from . import get_knowledge

    return get_knowledge()


def _print(obj: Any, as_json: bool = True) -> None:
    print(json.dumps(obj, indent=1, ensure_ascii=False, default=str) if as_json else obj)


def _run_dir(arg: str | None) -> Path | None:
    from ..config import RUNS

    if not arg:
        return None
    if arg == "latest":
        f = RUNS / "LATEST"
        if f.exists():
            return RUNS / f.read_text().strip()
        runs = sorted(d for d in RUNS.iterdir() if d.is_dir() and (d / "slides.json").exists())
        return runs[-1] if runs else None
    p = Path(arg)
    return p if p.is_dir() else RUNS / arg


def cmd_ingest(a) -> None:
    from .models import DocMeta

    defaults = DocMeta(
        source_type=a.source_type,
        reliability=a.reliability,
        geography=a.geography or "",
        year=a.year,
        publisher=a.publisher or "",
    )
    writer = None
    if a.llm_context:
        from .context import llm_context_writer

        writer = llm_context_writer()
    reports = _kb().ingest(
        evidence=not a.no_evidence,
        paths=[Path(p) for p in a.path or []],
        collection=a.collection,
        defaults=defaults,
        context_writer=writer,
    )
    _print([r.as_dict() for r in reports])
    _print(_kb().stats())


def cmd_search(a) -> None:
    from .models import Filters

    f = Filters(
        geography=a.geography,
        min_reliability=a.min_reliability,
        source_type=a.source_type or None,
        topics=a.topic or None,
        year_min=a.year_min,
        year_max=a.year_max,
        collection=a.collection or None,
    )
    hits = _kb().search(a.query, k=a.k, filters=f, mode=a.mode, rerank=True if a.rerank else None)
    if a.json:
        _print([h.to_public() for h in hits])
        return
    for i, h in enumerate(hits, 1):
        quoted = ",".join(s.evidence_id for s in h.quote_spans)
        print(f"{i:>2}. {h.cite()}  score={h.score:.4f} ranks={h.ranks}" + (f"  quote:{quoted}" if quoted else ""))
        print(f"    {h.meta.title[:90]}" + (f" | {h.section[:60]}" if h.section else ""))
        print("    " + " ".join(h.text.split())[:300] + "\n")


def cmd_graph(a) -> None:
    kb = _kb()
    kg = kb.graph(_run_dir(a.run))
    if a.export:
        out = Path(a.export)
        out.mkdir(parents=True, exist_ok=True)
        (out / "knowledge_graph.json").write_text(json.dumps(kg.to_json(), indent=1, default=str))
        kg.write_graphml(out / "knowledge_graph.graphml")
        print(f"wrote {out / 'knowledge_graph.json'} and {out / 'knowledge_graph.graphml'}")
    if a.impact:
        _print(kg.impact_of(a.impact))
    if a.evidence_for:
        _print([{k: e[k] for k in ("id", "label", "depth", "via")} for e in kg.evidence_for(a.evidence_for)])
    if a.gaps:
        _print(
            {
                "requirements_without_slide": [n["id"] for n in kg.requirements_without("slide")],
                "levers_without_evidence": [n["id"] for n in kg.unsupported("lever")],
                "root_causes_without_evidence": [n["id"] for n in kg.unsupported("root_cause")],
            }
        )
    if not (a.impact or a.evidence_for or a.gaps):
        _print(kg.stats())


def cmd_methods(a) -> None:
    kb = _kb()
    if a.cases:
        cases = kb.cases(query=a.query, lever=a.lever)
        if a.json:
            _print([c.model_dump() for c in cases])
        for c in [] if a.json else cases:
            print(f"{c.id} [{c.reliability}] {c.retailer}: {c.result}")
        return
    if a.applies_to or a.check or a.verified is not None:
        rules = kb.rules(query=a.query, method=a.method, applies_to=a.applies_to, check=a.check, verified=a.verified)
        if a.json:
            _print([r.model_dump() for r in rules])
        else:
            for r in rules:
                print(f"[{r.id}] ({r.check}, {'verified' if r.verified else 'unverified'}) {r.rule}")
        return
    ms = kb.methods(a.query, a.category)
    if a.json:
        _print([m.model_dump() for m in ms])
        return
    for m in ms:
        print(f"{m.id} [{m.category}] {m.name} - {len(m.rules)} rules")


def cmd_sql(a) -> None:
    _print(_kb().sql(a.query, params=a.param or None, max_rows=a.max_rows).as_dict())


def cmd_load_table(a) -> None:
    _print({"tables": _kb().load_table(Path(a.file), a.table)})


def cmd_tables(a) -> None:
    _print(_kb().tables())


def cmd_stats(a) -> None:
    _print(_kb().stats())


def cmd_eval(a) -> None:
    from .evaluation import load_eval, run_eval

    kb = _kb()
    kb.ensure_index()
    res = run_eval(kb.retriever, load_eval(), mode=a.mode, rerank=a.rerank)
    if not a.verbose:
        res.pop("per_query")
    _print({"embed_model": kb.embedder.name, **res})


def add_kb_parser(sub: argparse._SubParsersAction) -> None:
    kb = sub.add_parser("kb", help="knowledge base: ingest, search, graph, methods, SQL")
    s = kb.add_subparsers(dest="kb_cmd", required=True)

    p = s.add_parser("ingest", help="index the evidence pack (incremental) and optional files")
    p.add_argument("--path", action="append", help="file or directory (PDF, DOCX, XLSX/CSV, MD/TXT, HTML)")
    p.add_argument("--collection", default="client")
    p.add_argument("--no-evidence", action="store_true")
    p.add_argument("--source-type", default="client")
    p.add_argument("--reliability", default="B")
    p.add_argument("--geography")
    p.add_argument("--publisher")
    p.add_argument("--year", type=int)
    p.add_argument("--llm-context", action="store_true", help="LLM-written context sentence per chunk (costs money)")
    p.set_defaults(fn=cmd_ingest)

    p = s.add_parser("search", help="hybrid search with provenance")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=8)
    p.add_argument("--geography")
    p.add_argument("--min-reliability")
    p.add_argument("--source-type", action="append")
    p.add_argument("--topic", action="append")
    p.add_argument("--year-min", type=int)
    p.add_argument("--year-max", type=int)
    p.add_argument("--collection", action="append")
    p.add_argument("--mode", choices=["hybrid", "bm25", "dense"], default="hybrid")
    p.add_argument("--rerank", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_search)

    p = s.add_parser("graph", help="build / export / query the knowledge graph")
    p.add_argument("--run", default="latest", help="'latest', a run id or a run directory ('' for data only)")
    p.add_argument("--export", nargs="?", const="runs/knowledge_graph", help="write JSON + GraphML to DIR")
    p.add_argument("--impact", help="what depends on this node (e.g. C-01, K-OSA, DB-20)")
    p.add_argument("--evidence-for", help="evidence behind a node (e.g. L1, LV-SALES-01, S03)")
    p.add_argument("--gaps", action="store_true", help="requirements without slides, unsupported levers")
    p.set_defaults(fn=cmd_graph)

    p = s.add_parser("methods", help="method library, rules and cases")
    p.add_argument("query", nargs="?")
    p.add_argument("--category")
    p.add_argument("--method")
    p.add_argument("--applies-to")
    p.add_argument("--check", choices=["code", "llm", "human"])
    p.add_argument("--verified", type=lambda v: v.lower() in {"1", "true", "yes"}, default=None)
    p.add_argument("--cases", action="store_true")
    p.add_argument("--lever")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_methods)

    p = s.add_parser("sql", help="read-only SQL over loaded client tables")
    p.add_argument("query")
    p.add_argument("--param", action="append")
    p.add_argument("--max-rows", type=int, default=200)
    p.set_defaults(fn=cmd_sql)

    p = s.add_parser("load-table", help="load a CSV/XLSX into the SQL store")
    p.add_argument("file")
    p.add_argument("--table")
    p.set_defaults(fn=cmd_load_table)

    s.add_parser("tables", help="schema of loaded client tables").set_defaults(fn=cmd_tables)
    s.add_parser("stats", help="index statistics").set_defaults(fn=cmd_stats)

    p = s.add_parser("eval", help="retrieval eval (recall@k) on data/knowledge/retrieval_eval.yaml")
    p.add_argument("--mode", choices=["hybrid", "bm25", "dense"], default="hybrid")
    p.add_argument("--rerank", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(fn=cmd_eval)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="horizon")
    add_kb_parser(ap.add_subparsers(dest="cmd", required=True))
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main(sys.argv[1:])
