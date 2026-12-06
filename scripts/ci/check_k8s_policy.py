#!/usr/bin/env python3
"""Policy checks on rendered Kubernetes manifests (stdin or files), beyond schema validation.

Enforces what this repo promises in docs/ARCHITECTURE.md §6 for every pod template:
  - Pod Security "restricted": runAsNonRoot, seccomp RuntimeDefault, no privilege escalation,
    all capabilities dropped
  - readOnlyRootFilesystem on every container
  - CPU/memory requests and a memory limit on every container
  - liveness + readiness probes on long-running containers (Deployments/StatefulSets)
  - no mutable ":latest" image except the base placeholders that overlays retag
  - no ServiceAccount token automounted
Usage: kustomize build deploy/k8s/overlays/prod-gcc | python scripts/ci/check_k8s_policy.py [--allow-latest]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"}


def pod_spec(obj: dict) -> dict:
    spec = obj["spec"]
    if obj["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return spec["template"]["spec"]


def check(obj: dict, allow_latest: bool) -> list[str]:
    name = f"{obj['kind']}/{obj['metadata']['name']}"
    ps = pod_spec(obj)
    errs: list[str] = []
    psc = ps.get("securityContext", {})
    if psc.get("runAsNonRoot") is not True:
        errs.append(f"{name}: pod securityContext.runAsNonRoot must be true")
    if psc.get("seccompProfile", {}).get("type") not in ("RuntimeDefault", "Localhost"):
        errs.append(f"{name}: pod seccompProfile must be RuntimeDefault")
    if ps.get("automountServiceAccountToken") is not False:
        errs.append(f"{name}: automountServiceAccountToken must be false")
    long_running = obj["kind"] in ("Deployment", "StatefulSet", "DaemonSet")
    for kind, containers in (("initContainer", ps.get("initContainers", [])), ("container", ps["containers"])):
        for c in containers:
            cn = f"{name} {kind} {c['name']}"
            sc = c.get("securityContext", {})
            if sc.get("allowPrivilegeEscalation") is not False:
                errs.append(f"{cn}: allowPrivilegeEscalation must be false")
            if "ALL" not in sc.get("capabilities", {}).get("drop", []):
                errs.append(f"{cn}: capabilities.drop must include ALL")
            if sc.get("readOnlyRootFilesystem") is not True:
                errs.append(f"{cn}: readOnlyRootFilesystem must be true")
            res = c.get("resources", {})
            if not {"cpu", "memory"} <= set(res.get("requests", {})):
                errs.append(f"{cn}: cpu and memory requests required")
            if "memory" not in res.get("limits", {}):
                errs.append(f"{cn}: memory limit required")
            img = c.get("image", "")
            if (img.endswith(":latest") or ":" not in img.rsplit("/", 1)[-1]) and not allow_latest:
                errs.append(f"{cn}: image must be pinned (got {img!r})")
            if long_running and kind == "container":
                for probe in ("livenessProbe", "readinessProbe"):
                    if probe not in c:
                        errs.append(f"{cn}: {probe} required")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--allow-latest", action="store_true", help="base renders still use placeholder tags")
    a = ap.parse_args()
    texts = [Path(f).read_text() for f in a.files] or [sys.stdin.read()]
    errors: list[str] = []
    n = 0
    for text in texts:
        for obj in yaml.safe_load_all(text):
            if obj and obj.get("kind") in WORKLOADS:
                n += 1
                errors += check(obj, a.allow_latest)
    for e in errors:
        print(f"POLICY: {e}")
    print(f"checked {n} workloads: {'OK' if not errors else f'{len(errors)} violation(s)'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
