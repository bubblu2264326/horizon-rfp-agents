"""Typed knowledge graph of the engagement: requirements, KPIs, constraints, root causes, levers,
evidence and sources, claims, benchmarks, assumptions, costs, facts, slides and client data entities.

Design (see docs/knowledge.md): a *deterministic property graph* built from the system's own typed
artefacts (RFP YAML, evidence pack, benchmarks, business-case inputs, run outputs) - no LLM entity
extraction, so it is exact, free and reproducible. Persisted as node/edge tables (SQLite or Postgres,
JSON properties) and loaded into a NetworkX ``MultiDiGraph`` for traversal.

Edge convention: **``A -> B`` means "A depends on / is justified by B"** (slide -> requirement it answers,
claim -> evidence it cites, lever -> assumption it uses, cost -> budget constraint ...). Hence
* impact of changing B  = every node that can reach B  (``nx.ancestors``);
* what supports A       = what A can reach             (``nx.descendants``).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from ..config import DATA

NODE_TYPES = {
    "rfp": "The client RFP document",
    "requirement": "RFP requirement R-xx",
    "kpi": "Client KPI K-xx with today/target",
    "constraint": "Hard constraint C-xx",
    "benchmark": "Evidence-backed achievable range for a KPI",
    "evidence": "Evidence item DB-xx (claim + verbatim quote)",
    "source": "Cached source document (content-hashed)",
    "assumption": "Business-case assumption A-xx",
    "bc_lever": "Valued business-case lever (L1...)",
    "cost": "Programme cost line CO-xx",
    "business_case": "The computed business case",
    "fact": "Registered number shown in the deck",
    "branch": "Issue-tree branch",
    "root_cause": "Root cause RC-xx",
    "workstream": "SOW pillar analysis",
    "lever": "Research lever LV-xx",
    "claim": "Evidenced statement CL-xxx",
    "slide": "Deck slide Sxx",
    "table": "Client data table (DuckDB)",
    "column": "Column of a client table",
}
EDGE_TYPES = {
    "specifies": "requirement -> kpi it sets a target for",
    "assessed_against": "kpi -> benchmark range",
    "derived_from": "benchmark/assumption/fact -> evidence",
    "quoted_from": "evidence -> source document",
    "part_of": "requirement/constraint -> rfp; column -> table",
    "uses": "bc_lever -> assumption; fact -> number it displays",
    "constrained_by": "cost/lever/slide/business case -> constraint",
    "includes": "business_case -> lever/cost/assumption",
    "answers": "branch/workstream/slide -> requirement",
    "explains": "root_cause -> kpi",
    "moves": "lever -> kpi",
    "feeds": "research lever -> business-case lever",
    "contains": "workstream -> lever",
    "supported_by": "root_cause/lever/claim/slide -> evidence",
    "states": "claim -> root_cause/lever/kpi it was made for",
    "cites": "slide -> evidence",
    "shows": "slide -> fact",
}

# research lever "business_case_lever" values -> business-case assumption that values them
LEVER_ASSUMPTION = {"waste": "A-WASTE", "lost_sales": "A-LOST", "inventory": "A-INV", "labour": "A-LABOUR"}


class KnowledgeGraph:
    def __init__(self, g: nx.MultiDiGraph | None = None):
        self.g = g if g is not None else nx.MultiDiGraph()

    # ------------------------------------------------------------------ building blocks
    def add_node(self, nid: str, ntype: str, label: str = "", **props: Any) -> str:
        if nid in self.g:
            self.g.nodes[nid]["props"].update({k: v for k, v in props.items() if v is not None})
            if label and not self.g.nodes[nid].get("label"):
                self.g.nodes[nid]["label"] = label
        else:
            self.g.add_node(
                nid, type=ntype, label=label or nid, props={k: v for k, v in props.items() if v is not None}
            )
        return nid

    def add_edge(self, src: str, dst: str, etype: str, **props: Any) -> None:
        if src not in self.g or dst not in self.g:
            return  # dangling references are dropped (and visible via validate())
        if not any(d.get("type") == etype for d in self.g.get_edge_data(src, dst, default={}).values()):
            self.g.add_edge(src, dst, key=etype, type=etype, props=props)

    def nodes_of(self, ntype: str) -> list[str]:
        return sorted(n for n, d in self.g.nodes(data=True) if d["type"] == ntype)

    def node(self, nid: str) -> dict[str, Any]:
        d = self.g.nodes[nid]
        return {"id": nid, "type": d["type"], "label": d.get("label", nid), "props": d.get("props", {})}

    def resolve(self, ref: str) -> str | None:
        """Map a bare id (R-01, K-OSA, DB-20, CL-001, S03, A-WASTE, L1, CO-SAAS, LV-..., RC-01) to a node id."""
        if ref in self.g:
            return ref
        for prefix in (
            "req",
            "kpi",
            "con",
            "ev",
            "asm",
            "bcl",
            "cost",
            "rc",
            "lv",
            "claim",
            "slide",
            "branch",
            "bench",
        ):
            nid = f"{prefix}:{ref}"
            if nid in self.g:
                return nid
        return None

    # ------------------------------------------------------------------ builders
    def add_rfp(self, rfp: dict[str, Any]) -> None:
        root = self.add_node("rfp", "rfp", rfp.get("client", "RFP"), version=rfp.get("version"))
        for k in rfp.get("kpis", []):
            self.add_node(
                f"kpi:{k['id']}", "kpi", k["name"], **{x: k.get(x) for x in ("unit", "today", "target", "better")}
            )
        for r in rfp.get("requirements", []):
            nid = self.add_node(f"req:{r['id']}", "requirement", r["text"], category=r.get("category"))
            self.add_edge(nid, root, "part_of")
            if r.get("category") == "kpi":
                kid = _match_kpi(r["text"], rfp.get("kpis", []))
                if kid:
                    self.add_edge(nid, f"kpi:{kid}", "specifies")
        for c in rfp.get("constraints", []):
            nid = self.add_node(
                f"con:{c['id']}", "constraint", c["text"], kind=c.get("kind"), params=c.get("params", {})
            )
            self.add_edge(nid, root, "part_of")

    def add_evidence(self, items: list[dict[str, Any]], doc_of: dict[str, tuple[str, str]] | None = None) -> None:
        """``doc_of``: evidence id -> (source doc id, title) from the KB index; else source files are used."""
        for e in items:
            nid = self.add_node(
                f"ev:{e['id']}",
                "evidence",
                e.get("claim", e["id"]),
                metric=e.get("metric"),
                value=e.get("value"),
                unit=e.get("unit"),
                year=e.get("year"),
                geography=e.get("geography"),
                publisher=e.get("publisher"),
                source_type=e.get("source_type"),
                reliability=e.get("reliability"),
                topics=e.get("topics", []),
                quote=e.get("quote"),
                url=e.get("url"),
            )
            if doc_of and e["id"] in doc_of:
                did, title = doc_of[e["id"]]
                src = self.add_node(f"src:{did[:16]}", "source", title, doc_id=did)
            elif e.get("source_file"):
                src = self.add_node(f"src:{e['source_file']}", "source", e.get("title") or e["source_file"])
            else:
                continue
            self.add_edge(nid, src, "quoted_from")

    def add_benchmarks(self, ranges: dict[str, Any], region: str | None = None) -> None:
        """Global ranges (``kpi_ranges.yaml``) or a regional overlay (e.g. ``kpi_ranges_gcc.yaml``).

        Regional entries become ``bench:<KPI>@<REGION>``; an entry without its own low/high only adds
        regional context evidence to the global benchmark node.
        """
        for kid, r in ranges.items():
            if not isinstance(r, dict):
                continue
            if region:
                if r.get("low") is None or r.get("high") is None:
                    for eid in r.get("evidence_ids", []):
                        self.add_edge(f"bench:{kid}", f"ev:{eid}", "derived_from", region=region)
                    continue
                nid = self.add_node(
                    f"bench:{kid}@{region}",
                    "benchmark",
                    f"{kid} {region} {r['low']}-{r['high']}",
                    low=r["low"],
                    high=r["high"],
                    region=region,
                    basis=r.get("basis"),
                )
                self.add_edge(f"kpi:{kid}", nid, "assessed_against", region=region)
                for eid in r.get("evidence_ids", []):
                    self.add_edge(nid, f"ev:{eid}", "derived_from")
                continue
            nid = self.add_node(
                f"bench:{kid}",
                "benchmark",
                f"{kid} achievable {r.get('low')}-{r.get('high')}",
                low=r.get("low"),
                high=r.get("high"),
                basis=r.get("basis"),
            )
            self.add_edge(f"kpi:{kid}", nid, "assessed_against")
            for eid in r.get("evidence_ids", []):
                self.add_edge(nid, f"ev:{eid}", "derived_from")

    def add_business_case(self, bc: dict[str, Any]) -> None:
        hub = self.add_node("bc:model", "business_case", "Business case", config=bc.get("config", {}))
        for a in bc.get("assumptions", []):
            nid = self.add_node(
                f"asm:{a['id']}",
                "assumption",
                a["name"],
                low=a.get("low"),
                base=a.get("base"),
                high=a.get("high"),
                kind=a.get("kind"),
            )
            self.add_edge(hub, nid, "includes")
            for eid in a.get("evidence_ids", []):
                self.add_edge(nid, f"ev:{eid}", "derived_from")
        for lv in bc.get("levers", []):
            nid = self.add_node(
                f"bcl:{lv['id']}",
                "bc_lever",
                lv["name"],
                node=lv.get("node"),
                first_measurable_month=lv.get("first_measurable_month"),
            )
            self.add_edge(hub, nid, "includes")
            for a in (lv.get("inputs") or {}).values():
                self.add_edge(nid, f"asm:{a}", "uses")
            for c in self._constraints("time_to_value", "no_double_count"):
                self.add_edge(nid, c, "constrained_by")
        for co in bc.get("costs", []):
            nid = self.add_node(f"cost:{co['id']}", "cost", co["name"], by_year=co.get("by_year"), gate=co.get("gate"))
            self.add_edge(hub, nid, "includes")
            for c in self._constraints("budget_cap"):
                self.add_edge(nid, c, "constrained_by")
            for eid in co.get("evidence_ids", []):
                self.add_edge(nid, f"ev:{eid}", "derived_from")
        for c in self._constraints("budget_cap", "time_to_value", "no_double_count"):
            self.add_edge(hub, c, "constrained_by")

    def _constraints(self, *kinds: str) -> list[str]:
        return [n for n in self.nodes_of("constraint") if self.g.nodes[n]["props"].get("kind") in kinds]

    def add_run(self, run_dir: Path) -> None:
        """Research outputs, claims, facts and slides of one pipeline run (any subset may be present)."""
        rd = Path(run_dir)
        research = _read_json(rd / "research.json")
        if research:
            self._add_research(research)
        for c in _read_json(rd / "claims.json") or []:
            nid = self.add_node(
                f"claim:{c['id']}",
                "claim",
                c["text"],
                kind=c.get("kind"),
                verified=c.get("verified"),
                quote=c.get("quote"),
                problem=c.get("problem"),
            )
            if c.get("evidence_id"):
                self.add_edge(nid, f"ev:{c['evidence_id']}", "supported_by", verified=bool(c.get("verified")))
            origin = c.get("origin") or ""
            kind, _, oid = origin.partition(":")
            target = {"root_cause": f"rc:{oid}", "lever": f"lv:{oid}", "kpi": f"kpi:{oid}"}.get(kind)
            if target:
                self.add_edge(nid, target, "states")
        facts = _read_json(rd / "facts.json") or {}
        for key, f in facts.items() if isinstance(facts, dict) else []:
            self._add_fact(key, f)
        for s in _read_json(rd / "slides.json") or []:
            nid = self.add_node(
                f"slide:{s['id']}",
                "slide",
                s.get("title", s["id"]),
                layout=s.get("layout"),
                revision=s.get("revision"),
                takeaway=s.get("takeaway"),
            )
            for r in s.get("requirement_ids", []):
                self.add_edge(nid, f"req:{r}", "answers")
            for e in s.get("evidence_ids", []):
                self.add_edge(nid, f"ev:{e}", "cites")
            for f in s.get("facts") or []:
                fk = f.get("key") if isinstance(f, dict) else f
                if fk:
                    if f"fact:{fk}" not in self.g and isinstance(f, dict):
                        self._add_fact(fk, f)
                    self.add_edge(nid, f"fact:{fk}", "shows")
            for c in self._constraints("deck_format"):
                self.add_edge(nid, c, "constrained_by")

    def _add_research(self, r: dict[str, Any]) -> None:
        tree = r.get("issue_tree") or {}
        for b in tree.get("branches", []):
            nid = self.add_node(f"branch:{b.get('id')}", "branch", b.get("question", ""))
            for rid in b.get("requirement_ids", []):
                self.add_edge(nid, f"req:{rid}", "answers")
        for rc in tree.get("root_causes", []):
            nid = self.add_node(
                f"rc:{rc['id']}",
                "root_cause",
                rc["title"],
                mechanism=rc.get("mechanism"),
                diagnostic_test=rc.get("diagnostic_test"),
            )
            for k in rc.get("kpi_ids", []):
                self.add_edge(nid, f"kpi:{k}", "explains")
            for pt in rc.get("support", []):
                if pt.get("evidence_id"):
                    self.add_edge(nid, f"ev:{pt['evidence_id']}", "supported_by")
        for i, ws in enumerate(r.get("workstreams", []), 1):
            wid = self.add_node(
                f"ws:{i}", "workstream", ws.get("pillar", f"Workstream {i}"), data_gaps=ws.get("data_gaps")
            )
            for rid in ws.get("requirement_ids", []):
                self.add_edge(wid, f"req:{rid}", "answers")
            for lv in ws.get("levers", []):
                nid = self.add_node(
                    f"lv:{lv['id']}",
                    "lever",
                    lv["name"],
                    time_to_value=lv.get("time_to_value"),
                    data_maturity_needed=lv.get("data_maturity_needed"),
                    risks=lv.get("risks"),
                )
                self.add_edge(wid, nid, "contains")
                for k in lv.get("kpi_ids", []):
                    self.add_edge(nid, f"kpi:{k}", "moves")
                for pt in lv.get("support", []):
                    if pt.get("evidence_id"):
                        self.add_edge(nid, f"ev:{pt['evidence_id']}", "supported_by")
                asm = LEVER_ASSUMPTION.get(lv.get("business_case_lever") or "")
                for bcl in self.nodes_of("bc_lever"):
                    if asm and any(
                        t == f"asm:{asm}" for _, t, d in self.g.out_edges(bcl, data=True) if d["type"] == "uses"
                    ):
                        self.add_edge(nid, bcl, "feeds")
                cons = ["exclusion", "no_harm"] + (["time_to_value"] if lv.get("time_to_value") != "0-6 months" else [])
                cons += ["data_maturity"] if lv.get("data_maturity_needed") in {"medium", "high"} else []
                for c in self._constraints(*cons):
                    self.add_edge(nid, c, "constrained_by")

    def _add_fact(self, key: str, f: dict[str, Any]) -> None:
        nid = self.add_node(
            f"fact:{key}", "fact", f.get("description") or key, display=f.get("display"), provenance=f.get("provenance")
        )
        refs = f.get("refs") or []
        for ref in refs:
            if ref == "CO-*":
                for c in self.nodes_of("cost"):
                    self.add_edge(nid, c, "uses")
                continue
            target = self.resolve(ref) or ("rfp" if ref == "RFP" else None)
            if target:
                self.add_edge(nid, target, "derived_from" if target.startswith("ev:") else "uses")
        if f.get("provenance") == "business_case" and "bc:model" in self.g:
            self.add_edge(nid, "bc:model", "uses")
        if f.get("provenance") == "realism":
            for k in self.nodes_of("kpi"):
                if f".{k.split('-', 1)[1].lower()}." in f".{key}.":
                    self.add_edge(nid, f"bench:{k[4:]}" if f"bench:{k[4:]}" in self.g else k, "uses")

    def add_tables(self, schema: dict[str, dict[str, Any]]) -> None:
        """Client data entities from the SQL store (tables and columns)."""
        for t, info in schema.items():
            tid = self.add_node(f"table:{t}", "table", t, rows=info.get("rows"))
            for c in info.get("columns", []):
                cid = self.add_node(f"column:{t}.{c['name']}", "column", c["name"], dtype=c.get("type"))
                self.add_edge(cid, tid, "part_of")

    # ------------------------------------------------------------------ queries
    SUPPORT_EDGES = frozenset({"supported_by", "derived_from", "uses", "cites", "shows", "feeds", "includes", "states"})

    def evidence_for(self, node: str, max_depth: int = 4, via: set[str] | None = None) -> list[dict[str, Any]]:
        """Evidence items that justify ``node`` - directly or through claims, assumptions, facts, levers.

        Only justification edges are followed (``SUPPORT_EDGES``), so a lever does not inherit the
        evidence behind the KPI it moves. Results are ordered by distance; ``via`` lists the path.
        """
        nid = self.resolve(node)
        if nid is None:
            raise KeyError(node)
        allowed = via or self.SUPPORT_EDGES
        view = nx.subgraph_view(self.g, filter_edge=lambda s, t, k: self.g.edges[s, t, k]["type"] in allowed)
        paths = nx.single_source_shortest_path(view, nid, cutoff=max_depth)
        out = []
        for n, path in sorted(paths.items(), key=lambda x: (len(x[1]), x[0])):
            if n != nid and self.g.nodes[n]["type"] == "evidence":
                out.append({**self.node(n), "depth": len(path) - 1, "via": path[1:-1]})
        return out

    def requirements_without(self, ntype: str = "slide") -> list[dict[str, Any]]:
        """Requirements that no node of ``ntype`` answers (default: requirements with no slide)."""
        out = []
        for r in self.nodes_of("requirement"):
            if not any(self.g.nodes[s]["type"] == ntype for s in self.g.predecessors(r)):
                out.append(self.node(r))
        return out

    def impact_of(self, node: str) -> dict[str, Any]:
        """Everything that depends (transitively) on ``node`` - what to revisit if it changes."""
        nid = self.resolve(node)
        if nid is None:
            raise KeyError(node)
        affected = nx.ancestors(self.g, nid)
        by_type: dict[str, list[str]] = {}
        for n in sorted(affected):
            by_type.setdefault(self.g.nodes[n]["type"], []).append(n)
        return {
            "node": self.node(nid),
            "affected_count": len(affected),
            "by_type": by_type,
            "slides_to_revise": by_type.get("slide", []),
        }

    def unsupported(self, ntype: str) -> list[dict[str, Any]]:
        """Nodes of ``ntype`` with no path to any evidence item (e.g. levers or root causes without support)."""
        return [self.node(n) for n in self.nodes_of(ntype) if not self.evidence_for(n, max_depth=6)]

    def neighbours(self, node: str) -> dict[str, Any]:
        nid = self.resolve(node)
        if nid is None:
            raise KeyError(node)
        return {
            "node": self.node(nid),
            "out": [{"type": d["type"], **self.node(t)} for _, t, d in self.g.out_edges(nid, data=True)],
            "in": [{"type": d["type"], **self.node(s)} for s, _, d in self.g.in_edges(nid, data=True)],
        }

    def validate(self) -> dict[str, Any]:
        unknown_types = sorted({d["type"] for _, d in self.g.nodes(data=True)} - set(NODE_TYPES))
        return {"unknown_node_types": unknown_types, "isolated": sorted(nx.isolates(self.g))}

    def stats(self) -> dict[str, Any]:
        return {
            "nodes": self.g.number_of_nodes(),
            "edges": self.g.number_of_edges(),
            "node_types": dict(Counter(d["type"] for _, d in self.g.nodes(data=True))),
            "edge_types": dict(Counter(d["type"] for _, _, d in self.g.edges(data=True))),
        }

    # ------------------------------------------------------------------ persistence / export
    def records(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        nodes = [self.node(n) for n in self.g.nodes]
        edges = [
            {"source": s, "target": t, "type": d["type"], "props": d.get("props", {})}
            for s, t, d in self.g.edges(data=True)
        ]
        return nodes, edges

    @classmethod
    def from_records(cls, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> KnowledgeGraph:
        kg = cls()
        for n in nodes:
            kg.g.add_node(n["id"], type=n["type"], label=n.get("label", n["id"]), props=n.get("props", {}))
        for e in edges:
            kg.add_edge(e["source"], e["target"], e["type"], **(e.get("props") or {}))
        return kg

    def to_json(self) -> dict[str, Any]:
        """Web-view friendly: {nodes:[{id,type,label,props}], edges:[{id,source,target,type}], types, stats}."""
        nodes, edges = self.records()
        for i, e in enumerate(edges):
            e["id"] = f"e{i}"
        return {
            "nodes": nodes,
            "edges": edges,
            "node_types": NODE_TYPES,
            "edge_types": EDGE_TYPES,
            "stats": self.stats(),
        }

    def write_graphml(self, path: Path) -> Path:
        """GraphML needs scalar attributes: props are serialised as a JSON string."""
        h = nx.MultiDiGraph()
        for n, d in self.g.nodes(data=True):
            h.add_node(
                n, type=d["type"], label=str(d.get("label", "")), props=json.dumps(d.get("props", {}), default=str)
            )
        for s, t, k, d in self.g.edges(keys=True, data=True):
            h.add_edge(s, t, key=k, type=d["type"], props=json.dumps(d.get("props", {}), default=str))
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        nx.write_graphml(h, path)
        return path


# ---------------------------------------------------------------------------------------- helpers


def _read_json(p: Path) -> Any:
    return json.loads(p.read_text()) if p.exists() else None


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]+", s.lower()) if len(t) > 2} - {"annual", "the", "from", "and"}


def _match_kpi(text: str, kpis: list[dict[str, Any]]) -> str | None:
    """KPI-category requirement -> KPI by word overlap with the KPI name (best unique match)."""
    head = text.split("$")[0].split("->")[0].split("(")[0]
    tok = _tokens(head)
    scored = sorted(((len(tok & _tokens(k["name"])), k["id"]) for k in kpis), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def build_graph(
    run_dir: Path | None = None,
    data_dir: Path = DATA,
    rfp: dict[str, Any] | None = None,
    doc_of: dict[str, tuple[str, str]] | None = None,
    tables: dict[str, dict[str, Any]] | None = None,
) -> KnowledgeGraph:
    """Assemble the graph from the data directory and (optionally) one run's artefacts.

    ``rfp`` overrides the shipped RFP (e.g. a revised one from ``run_dir/rfp.json``).
    """
    kg = KnowledgeGraph()
    if rfp is None and run_dir and (Path(run_dir) / "rfp.json").exists():
        rfp = json.loads((Path(run_dir) / "rfp.json").read_text())
    if rfp is None:
        rfp = yaml.safe_load((data_dir / "rfp" / "horizon.yaml").read_text())
    kg.add_rfp(rfp)
    ev_path = data_dir / "evidence" / "evidence.yaml"
    if ev_path.exists():
        kg.add_evidence(yaml.safe_load(ev_path.read_text()) or [], doc_of)
    bench = data_dir / "benchmarks" / "kpi_ranges.yaml"
    if bench.exists():
        kg.add_benchmarks(yaml.safe_load(bench.read_text()) or {})
    for overlay in sorted((data_dir / "benchmarks").glob("kpi_ranges_*.yaml")):  # e.g. kpi_ranges_gcc.yaml
        kg.add_benchmarks(yaml.safe_load(overlay.read_text()) or {}, region=overlay.stem.split("_")[-1].upper())
    bc = data_dir / "assumptions" / "business_case.yaml"
    if bc.exists():
        kg.add_business_case(yaml.safe_load(bc.read_text()) or {})
    if run_dir:
        kg.add_run(Path(run_dir))
    if tables:
        kg.add_tables(tables)
    return kg
