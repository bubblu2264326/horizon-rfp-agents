"""Run artefacts: deck, state dump, gates, cost ledger, manifest, change report and trace.html."""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jinja2 import Template

from .config import DATA, SETTINGS
from .facts import PLACEHOLDER, render_text
from .render.extras import load_extras
from .render.pptx_renderer import DeckRenderer


def _h(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12] if p.exists() else "-"


def slide_texts(st, s) -> dict[str, Any]:
    c, f = s.content, st["facts"]
    r = lambda t: render_text(t, f)[0]
    keys = sorted({k for t in _all_text(c) for k in PLACEHOLDER.findall(t)})
    return {
        "id": s.id,
        "title": r(c.title),
        "layout": s.plan.layout,
        "chart": s.plan.chart,
        "left": ({"heading": r(c.left.heading), "bullets": [r(b) for b in c.left.bullets]} if c.left else None),
        "right": {"heading": r(c.right.heading), "bullets": [r(b) for b in c.right.bullets]},
        "takeaway": r(c.takeaway),
        "evidence_ids": c.evidence_ids,
        "assumption_flags": [r(a) for a in c.assumption_flags],
        "requirement_ids": s.plan.requirement_ids,
        "must_prove": r(s.plan.must_prove),
        "revision": s.revision,
        "facts": [
            {
                "key": k,
                "display": f[k].display,
                "provenance": f[k].provenance,
                "refs": f[k].refs,
                "description": f[k].description,
            }
            for k in keys
            if k in f
        ],
        "notes": r(c.speaker_notes),
    }


def _all_text(c) -> list[str]:
    out = [c.title, c.takeaway, c.speaker_notes, c.right.heading, *c.right.bullets, *c.assumption_flags]
    if c.left:
        out += [c.left.heading, *c.left.bullets]
    return out


def change_report(new: list[dict], old_dir: Path | None) -> dict[str, Any]:
    if not old_dir or not (old_dir / "slides.json").exists():
        return {}
    old = {s["id"]: s for s in json.loads((old_dir / "slides.json").read_text())}
    changed, same, added = [], [], []
    for s in new:
        o = old.get(s["id"])
        if not o:
            added.append(s["id"])
        elif json.dumps({k: s[k] for k in ("title", "left", "right", "takeaway")}, sort_keys=True) != json.dumps(
            {k: o[k] for k in ("title", "left", "right", "takeaway")}, sort_keys=True
        ):
            changed.append({"id": s["id"], "old_title": o["title"], "new_title": s["title"]})
        else:
            same.append(s["id"])
    removed = [i for i in old if i not in {s["id"] for s in new}]
    return {"baseline": old_dir.name, "changed": changed, "unchanged": same, "added": added, "removed": removed}


def write_outputs(st, pipeline, out: Path, baseline: Path | None = None, started: float | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    ev = pipeline.ev
    slides = st["slides"]
    renderer = DeckRenderer(
        st["rfp"], st["facts"], st["bc"], st["kpis"], ev, slides, extras=load_extras(out, st, st["facts"])
    )
    deck = renderer.render(out / "deck.pptx")
    renderer.write_qa(out, deck, renderer.render_html(out / "deck.html"))
    pdf = None
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        try:
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(out), str(deck)],
                check=True,
                capture_output=True,
                timeout=180,
            )
            pdf = out / "deck.pdf"
            if shutil.which("pdftoppm"):
                (out / "png").mkdir(exist_ok=True)
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "60", str(pdf), str(out / "png" / "slide")],
                    check=True,
                    capture_output=True,
                    timeout=180,
                )
        except Exception as e:  # rendering to PDF is optional
            print(f"[finalize] PDF export skipped: {e}")

    sl = [slide_texts(st, s) for s in slides]
    (out / "slides.json").write_text(json.dumps(sl, indent=1))
    gates = [[g.model_dump() for g in rnd] for rnd in st["gates_history"]]
    (out / "gates.json").write_text(json.dumps(gates, indent=1))
    ledger = pipeline.llm.ledger.summary()
    ledger["wall_clock_s"] = round(__import__("time").time() - started, 1) if started else None
    (out / "cost.json").write_text(
        json.dumps({"summary": ledger, "calls": [c.__dict__ for c in pipeline.llm.ledger.calls]}, indent=1, default=str)
    )
    research = st["research"]
    (out / "research.json").write_text(
        json.dumps(
            {
                "issue_tree": research["issue_tree"].model_dump(),
                "workstreams": [w.model_dump() for w in research["workstreams"]],
                "kpi_rationales": research["kpi_rationales"].model_dump(),
                "assumption_reviews": research["assumption_reviews"].model_dump(),
                "addenda": [a.model_dump() for a in st.get("addenda", [])],
            },
            indent=1,
        )
    )
    (out / "claims.json").write_text(json.dumps([c.model_dump() for c in st["claims"]], indent=1))
    (out / "business_case.json").write_text(json.dumps(st["bc"], indent=1, default=str))
    (out / "facts.json").write_text(
        json.dumps({k: v.model_dump() for k, v in st["facts"].items()}, indent=1, default=str)
    )
    (out / "critiques.json").write_text(
        json.dumps(
            [
                {
                    "round": c["round"],
                    "partner": c["partner"].model_dump(),
                    "ceo": c["ceo"].model_dump(),
                    "panel": c.get("panel"),
                }
                for c in st["critiques"]
            ],
            indent=1,
            default=str,
        )
    )
    quality = quality_summary(st)
    (out / "quality.json").write_text(json.dumps(quality, indent=1, default=str))
    if st.get("locks"):
        (out / "locks.json").write_text(st["locks"].model_dump_json(indent=1))
    (out / "rfp.json").write_text(st["rfp"].model_dump_json(indent=1))
    (out / "events.json").write_text(json.dumps(pipeline.events, indent=1))
    chg = change_report(sl, baseline)
    if chg:
        (out / "change_report.json").write_text(json.dumps(chg, indent=1))
    p = SETTINGS.profile
    manifest = {
        "run_id": out.name,
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "rfp_version": st["rfp"].version,
        "revision_note": st["rfp"].revision_note,
        "profile": p.name,
        "models": {
            "research": p.research.model,
            "strategy": p.strategy.model,
            "judge": p.judge.model,
            "verifier": p.verifier.model,
            "fallback": p.fallback.model,
        },
        "llm_mode": pipeline.llm.mode,
        "python": platform.python_version(),
        "input_hashes": {
            "evidence.yaml": _h(DATA / "evidence" / "evidence.yaml"),
            "business_case.yaml": _h(DATA / "assumptions" / "business_case.yaml"),
            "kpi_ranges.yaml": _h(DATA / "benchmarks" / "kpi_ranges.yaml"),
        },
        "qa_rounds": st["round"],
        "unresolved_issues": len(st.get("unresolved", [])),
        "final_gates": {g.gate: g.passed for g in st["gates_history"][st.get("kept_round", st["round"]) - 1]},
        "kept_round": st.get("kept_round", st["round"]),
        "quality": {
            k: quality[k]
            for k in ("stop_reason", "score_history", "judge_panel", "support_verifiers", "settings", "headline")
        },
        "cost": ledger,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    write_trace(st, out, sl, gates, manifest, chg, ev)
    return manifest


def quality_summary(st) -> dict[str, Any]:
    """Everything the quality layer decided, per round: for audit and for the stability score."""
    p = SETTINGS.profile
    locks = st.get("locks")
    return {
        "stop_reason": st.get("stop_reason") or "cap",
        "score_history": st.get("score_history", []),
        "kept_round": st.get("kept_round", st["round"]),
        "judge_panel": [s.model for s in p.panel],
        "support_verifiers": [s.model for s in p.verifiers],
        "settings": {
            "max_critique_rounds": SETTINGS.max_critique_rounds,
            "plateau_patience": SETTINGS.plateau_patience,
            "ghost_candidates": SETTINGS.ghost_candidates,
            "debate_rounds": SETTINGS.debate_rounds,
            "pairwise_tiebreak": SETTINGS.pairwise_tiebreak,
            "method_critics_llm": SETTINGS.method_critics_llm,
            "claim_strength_llm": SETTINGS.claim_strength_llm,
            "headline_polish": SETTINGS.headline_polish,
        },
        "headline": st.get("headline"),
        "governing_thought": st["ghost"].governing_thought,
        "verdicts": {k.kpi_id: k.verdict for k in st["kpis"]},
        "locks": locks.model_dump() if locks else None,
        "ghost_candidates": st.get("ghost_candidates", []),
        "debates": st.get("debates", []),
        "support": st.get("support_log", []),
        "method_critics": st.get("method_critics", []),
    }


TRACE = Template(r"""<!doctype html><html><head><meta charset="utf-8"><title>Trace - {{ m.run_id }}</title>
<style>
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;color:#1f2937;background:#f6f7f9}
header{background:#14213d;color:#fff;padding:18px 28px}header h1{margin:0;font-size:20px}
header p{margin:4px 0 0;color:#c7cfdd;font-size:13px}main{padding:20px 28px;max-width:1300px}
h2{font-size:16px;color:#14213d;border-bottom:2px solid #b5462a;padding-bottom:4px;margin-top:28px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:12.5px}td,th{border:1px solid #e3e6eb;padding:5px 7px;vertical-align:top;text-align:left}
th{background:#14213d;color:#fff}.pass{color:#2e7d4f;font-weight:600}.fail{color:#b02a2a;font-weight:600}.warn{color:#c78a00;font-weight:600}
.kpi{display:inline-block;background:#fff;border:1px solid #e3e6eb;border-radius:6px;padding:8px 12px;margin:4px 6px 4px 0}
.kpi b{display:block;font-size:18px;color:#14213d}.slide{background:#fff;border:1px solid #e3e6eb;border-radius:6px;margin:10px 0;padding:12px 14px}
.slide h3{margin:0 0 6px;font-size:14px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px;font-size:12.5px}
.tag{display:inline-block;background:#eef1f6;border-radius:3px;padding:1px 5px;margin:1px;font-size:11px}
.q{color:#4b5563;font-style:italic}details{margin:4px 0}code{font-size:11.5px}a{color:#1d4ed8}
.muted{color:#6b7280;font-size:12px}
</style></head><body>
<header><h1>{{ rfp.client }} - multi-agent proposal trace</h1>
<p>Run {{ m.run_id }} | RFP {{ rfp.version }}{% if rfp.revision_note %} | revision: {{ rfp.revision_note }}{% endif %} |
profile {{ m.profile }} ({{ m.models.research }} writes, {{ m.models.judge }} judges)</p></header><main>
<div>
<span class="kpi">Slides<b>{{ slides|length }}</b></span>
<span class="kpi">QA rounds<b>{{ m.qa_rounds }}</b></span>
<span class="kpi">Final gates passed<b>{{ m.final_gates.values()|select|list|length }}/{{ m.final_gates|length }}</b></span>
<span class="kpi">LLM calls (cached)<b>{{ m.cost.calls }} ({{ m.cost.cache_hits }})</b></span>
<span class="kpi">Cost paid<b>${{ '%.3f'|format(m.cost.usd_paid) }}</b></span>
<span class="kpi">At list prices<b>${{ '%.3f'|format(m.cost.usd_list_price) }}</b></span>
<span class="kpi">Wall clock<b>{{ m.cost.wall_clock_s }}s</b></span>
<span class="kpi">Verified claims<b>{{ claims|selectattr('verified')|list|length }}/{{ claims|selectattr('kind','equalto','evidence')|list|length }}</b></span>
</div>
{% if chg %}<h2>Change report vs {{ chg.baseline }}</h2>
<p>Changed slides: {% for c in chg.changed %}<span class="tag">{{ c.id }}</span>{% endfor %} | unchanged:
{% for c in chg.unchanged %}<span class="tag">{{ c }}</span>{% endfor %} | added: {{ chg.added }} | removed: {{ chg.removed }}</p>
<table><tr><th>Slide</th><th>Before</th><th>After</th></tr>{% for c in chg.changed %}<tr><td>{{ c.id }}</td><td>{{ c.old_title }}</td><td>{{ c.new_title }}</td></tr>{% endfor %}</table>{% endif %}

<h2>Quality gates by round</h2>
<table><tr><th>Gate</th><th>Check</th>{% for r in gates %}<th>Round {{ loop.index }}</th>{% endfor %}</tr>
{% for g in gates[0] %}{% set gi = loop.index0 %}<tr><td>{{ g.gate }}</td><td>{{ g.name }} <span class="muted">({{ g.kind }})</span></td>
{% for r in gates %}{% set x = r[gi] %}<td class="{{ 'pass' if x.passed else ('fail' if x.blocking else 'warn') }}">{{ 'PASS' if x.passed else 'FAIL' }}<br><span class="muted">{{ x.details }}</span>
{% if x.issues %}<details><summary>{{ x.issues|length }} issue(s)</summary><ul>{% for i in x.issues[:12] %}<li>{{ i.slide_id or '' }} {{ i.problem }}</li>{% endfor %}</ul></details>{% endif %}</td>{% endfor %}</tr>{% endfor %}</table>

<h2>Traceability: requirement &rarr; slide &rarr; evidence</h2>
<table><tr><th>Req</th><th>Requirement</th><th>Slides</th><th>Evidence cited on those slides</th></tr>
{% for r in rfp.requirements %}<tr><td>{{ r.id }}</td><td>{{ r.text }}</td>
<td>{% for s in slides if r.id in s.requirement_ids %}<a href="#{{ s.id }}" class="tag">{{ s.id }}</a>{% else %}<span class="fail">MISSING</span>{% endfor %}</td>
<td>{% set seen = [] %}{% for s in slides if r.id in s.requirement_ids %}{% for e in s.evidence_ids if e not in seen %}{% set _ = seen.append(e) %}<a href="#{{ e }}" class="tag">{{ e }}</a>{% endfor %}{% endfor %}</td></tr>{% endfor %}</table>

<h2>KPI realism (computed in code)</h2>
<table><tr><th>KPI</th><th>Today</th><th>Target</th><th>Evidence range</th><th>Verdict</th><th>Rationale (Research agent)</th><th>Measurement</th></tr>
{% for k in kpis %}<tr><td>{{ k.name }}</td><td>{{ k.today }}</td><td>{{ k.target }}</td><td>{{ k.realistic_low }}-{{ k.realistic_high }}</td>
<td class="{{ {'Realistic':'pass','Stretch':'warn','Unrealistic':'fail'}[k.verdict] }}">{{ k.verdict }}</td><td>{{ k.rationale }}</td><td>{{ k.measurement_note }}</td></tr>{% endfor %}</table>

<h2>Slides (every number links to its provenance)</h2>
{% for s in slides %}<div class="slide" id="{{ s.id }}"><h3>{{ s.id }} - {{ s.title }} <span class="muted">[{{ s.layout }}{% if s.chart %}: {{ s.chart }}{% endif %}; revision {{ s.revision }}]</span></h3>
<div class="muted">Must prove: {{ s.must_prove }} | Requirements: {% for r in s.requirement_ids %}<span class="tag">{{ r }}</span>{% endfor %}</div>
<div class="cols"><div>{% if s.left %}<b>{{ s.left.heading }}</b><ul>{% for b in s.left.bullets %}<li>{{ b }}</li>{% endfor %}</ul>{% else %}<i>[code-rendered {{ s.chart }}]</i>{% endif %}</div>
<div><b>{{ s.right.heading }}</b><ul>{% for b in s.right.bullets %}<li>{{ b }}</li>{% endfor %}</ul></div></div>
<p><b>So what:</b> {{ s.takeaway }}</p>
<details><summary>Numbers used ({{ s.facts|length }}) and evidence</summary><table><tr><th>Fact key</th><th>Value</th><th>Provenance</th><th>Refs</th><th>Meaning</th></tr>
{% for f in s.facts %}<tr><td><code>{{ f.key }}</code></td><td>{{ f.display }}</td><td>{{ f.provenance }}</td><td>{{ f.refs|join(', ') }}</td><td>{{ f.description }}</td></tr>{% endfor %}</table>
<p>Evidence: {% for e in s.evidence_ids %}<a class="tag" href="#{{ e }}">{{ e }}</a>{% endfor %} | Flags: {{ s.assumption_flags|join('; ') }}</p></details></div>{% endfor %}

<h2>Partner and CEO critiques</h2>
{% for c in critiques %}<h3>Round {{ c.round }}</h3><table><tr><th>Persona</th><th>Verdict</th><th>Issues</th></tr>
{% for p in ['partner','ceo'] %}<tr><td>{{ p }}</td><td>{{ c[p].verdict }}</td><td><ul>{% for i in c[p].issues %}<li>[{{ i.severity }}] {{ i.slide_id }}: {{ i.problem }} <span class="muted">-> {{ i.fix }} ({{ i.owner }})</span></li>{% endfor %}</ul></td></tr>{% endfor %}</table>{% endfor %}
{% if unresolved %}<h3>Disclosed as open after the loop cap</h3><ul>{% for i in unresolved %}<li>{{ i.slide_id }}: {{ i.problem }}</li>{% endfor %}</ul>{% endif %}

<h2>Claims (quote-anchored, verified against cached sources)</h2>
<table><tr><th>Claim</th><th>Statement</th><th>Evidence</th><th>Quote</th><th>Status</th></tr>
{% for c in claims %}<tr><td>{{ c.id }}<br><span class="muted">{{ c.origin }}</span></td><td>{{ c.text }}</td><td>{{ c.evidence_id or '-' }}</td><td class="q">{{ c.quote or '' }}</td>
<td class="{{ 'pass' if c.verified else ('warn' if c.kind != 'evidence' else 'fail') }}">{{ 'verified' if c.verified else (c.kind if c.kind != 'evidence' else 'DROPPED: ' ~ c.problem) }}</td></tr>{% endfor %}</table>

<h2>Evidence pack</h2>
<table><tr><th>ID</th><th>Claim</th><th>Type / grade</th><th>Quote</th></tr>
{% for e in evidence %}<tr id="{{ e.id }}"><td>{{ e.id }}</td><td>{{ e.claim }}<br><a href="{{ e.url }}">{{ e.publisher }} {{ e.year }}</a></td><td>{{ e.source_type }} / {{ e.reliability }}</td><td class="q">"{{ e.quote }}"</td></tr>{% endfor %}</table>

<h2>Cost and calls by agent</h2>
<table><tr><th>Agent</th><th>Calls</th><th>Cache hits</th><th>Input tok</th><th>Output tok</th><th>Paid $</th><th>List-price $</th><th>LLM seconds</th></tr>
{% for a, v in m.cost.by_agent.items() %}<tr><td>{{ a }}</td><td>{{ v.calls }}</td><td>{{ v.cache_hits }}</td><td>{{ v.input_tokens }}</td><td>{{ v.output_tokens }}</td><td>{{ '%.4f'|format(v.usd) }}</td><td>{{ '%.4f'|format(v.list_usd) }}</td><td>{{ '%.0f'|format(v.latency_s) }}</td></tr>{% endfor %}</table>
<p class="muted">Repairs (schema re-asks): {{ m.cost.repairs }} | fallbacks: {{ m.cost.fallbacks }} | failed calls: {{ m.cost.failures }}</p>
</main></body></html>""")


def write_trace(st, out, slides, gates, manifest, chg, ev):
    html = TRACE.render(
        m=manifest,
        rfp=st["rfp"],
        slides=slides,
        gates=gates,
        kpis=st["kpis"],
        claims=[c.model_dump() for c in st["claims"]],
        critiques=[
            {"round": c["round"], "partner": c["partner"].model_dump(), "ceo": c["ceo"].model_dump()}
            for c in st["critiques"]
        ],
        unresolved=[i.model_dump() for i in st.get("unresolved", [])],
        chg=chg,
        evidence=list(ev.items.values()),
    )
    (out / "trace.html").write_text(html)
