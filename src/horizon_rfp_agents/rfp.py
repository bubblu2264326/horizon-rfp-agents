"""Load the RFP and apply typed revisions."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

from .config import DATA
from .state import RFP, RequirementDiff

DEFAULT_RFP = "horizon_gcc"  # the assessor targets the GCC; `HORIZON_RFP=horizon` selects the original brief


def default_rfp_path() -> Path:
    """The brief used when none is given: HORIZON_RFP (a name under data/rfp/ or a path), else the GCC brief."""
    ref = os.environ.get("HORIZON_RFP", DEFAULT_RFP)
    p = Path(ref)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p
    return DATA / "rfp" / f"{ref.removesuffix('.yaml')}.yaml"


def client_short(rfp: RFP) -> str:
    """How prompts and slides name the client: its first word ("Horizon" for the shipped brief, so the shipped
    brief's prompts, and with them the recorded cache keys, are byte-identical)."""
    return (rfp.client or "the client").split()[0]


def load_rfp(path: Path | None = None) -> RFP:
    return RFP.model_validate(yaml.safe_load((path or default_rfp_path()).read_text()))


def apply_diff(rfp: RFP, diff: RequirementDiff, version: str) -> RFP:
    """Apply a confirmed RequirementDiff deterministically. Unknown ids are rejected loudly."""
    d = copy.deepcopy(rfp.model_dump())
    kpis = {k["id"]: k for k in d["kpis"]}
    for ch in diff.kpi_changes:
        if ch["id"] not in kpis:
            raise ValueError(f"unknown KPI {ch['id']}")
        kpis[ch["id"]][ch["field"]] = ch["new_value"]
    cons = {c["id"]: c for c in d["constraints"]}
    for ch in diff.constraint_changes:
        cid = ch.get("id")
        if cid and cid in cons:
            cons[cid].update({k: v for k, v in ch.items() if k != "id" and v is not None})
        else:
            new_id = cid or f"C-{len(cons) + 1:02d}"
            cons[new_id] = {
                "id": new_id,
                "kind": ch.get("kind", "other"),
                "text": ch["text"],
                "params": ch.get("params", {}),
            }
    d["constraints"] = list(cons.values())
    reqs = {r["id"]: r for r in d["requirements"]}
    for ch in diff.requirement_changes:
        op = ch["op"]
        if op == "remove":
            reqs.pop(ch["id"], None)
        elif op == "edit":
            reqs[ch["id"]].update({k: ch[k] for k in ("text", "category") if ch.get(k)})
        elif op == "add":
            rid = ch.get("id") or f"R-{len(reqs) + 1:02d}"
            while rid in reqs:
                rid = f"R-{int(rid[2:]) + 1:02d}"
            reqs[rid] = {"id": rid, "text": ch["text"], "category": ch.get("category", "scope"), "source": "Revision"}
    d["requirements"] = list(reqs.values())
    d["deck"].update(diff.deck_changes or {})
    d["version"] = version
    d["revision_note"] = diff.summary
    return RFP.model_validate(d)


def save_rfp(rfp: RFP, path: Path) -> None:
    path.write_text(yaml.safe_dump(rfp.model_dump(), sort_keys=False, allow_unicode=True))
