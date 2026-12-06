# Runbook

Operational procedures for Horizon RFP agents. Architecture and rationale: [ARCHITECTURE.md](ARCHITECTURE.md).
Compliance obligations: [compliance.md](compliance.md). Commands assume the repository root.

Conventions: `NS=horizon` (prod) or `horizon-dev`; `K="kubectl -n $NS"`. Image references are always
`…@sha256:<digest>` in production; tags are for humans.

---

## 1. Deploy

### 1.1 Single host (docker compose)

```bash
cp .env.example .env            # fill every change-me: openssl rand -hex 32
#   HORIZON_DOMAIN=horizon.example.sa  (DNS A/AAAA -> this host; ports 80/443 open for ACME)
#   GATEWAY_CONFIG + LLM_GATEWAY_REGION/TRAINING/MAX_CLASS must describe the same thing
docker compose -f compose.yaml pull            # or build: docker compose -f compose.yaml build
docker compose -f compose.yaml up -d --wait    # migrate + bucket-init run first, then api/worker/web
docker compose -f compose.yaml ps
curl -fsS https://api.$HORIZON_DOMAIN/api/health
```

Developer machine: `make compose-up` (merges `compose.override.yaml`: local builds, replay mode,
data services on 127.0.0.1). Observability: add `--profile observability`; Grafana at
`https://grafana.<domain>` (dev: `http://127.0.0.1:3001`).

### 1.2 Kubernetes

Prerequisites (platform team): KEDA ≥ 2.16, External Secrets Operator (`external-secrets.io/v1`),
a NetworkPolicy-enforcing CNI, metrics-server, cert-manager, a Gateway API implementation (prod) or
an Ingress controller (dev), the `horizon-secret-store` ClusterSecretStore with all keys listed in
`deploy/k8s/base/external-secrets.yaml`, and node pools labelled as in
`deploy/k8s/overlays/prod-gcc/patches/placement.yaml`.

Release (CI produces the digests in `images.yml`):

```bash
cd deploy/k8s/overlays/prod-gcc
kustomize edit set image ghcr.io/horizon/horizon-api=me-riyadh-1.ocir.io/<ns>/horizon/horizon-api@sha256:<api-digest>
kustomize edit set image ghcr.io/horizon/horizon-web=me-riyadh-1.ocir.io/<ns>/horizon/horizon-web@sha256:<web-digest>
cd -
make k8s-render lint-infra                          # render + schema + policy checks
kubectl diff -f build/k8s/prod-gcc.yaml | less      # review

# 1) migrations first (Argo CD does this as a PreSync hook)
$K delete job migrate --ignore-not-found
kubectl apply -f build/k8s/prod-gcc.yaml --selector app.kubernetes.io/name=migrate
$K wait --for=condition=complete job/migrate --timeout=15m
# 2) everything else
kubectl apply -f build/k8s/prod-gcc.yaml
$K rollout status deploy/api deploy/web deploy/gateway deploy/worker --timeout=15m
```

Post-deploy checks (all must pass before announcing):

- [ ] `$K get pods` all Ready; no restarts in the last 10 minutes.
- [ ] `curl -fsS https://api.<domain>/api/health` and the console loads behind its login.
- [ ] Readiness from inside the cluster: `$K exec deploy/api -- env HEALTHCHECK_PATH=/readyz healthcheck` exits 0 (store, queue, object_store and events all `ok`).
- [ ] Replay smoke against prod with a dedicated `loadtest` tenant key (`horizon apikey --tenant loadtest`): `k6 run -e BASE_URL=https://api.<domain> -e API_KEY=hzn_… -e PROFILE=smoke loadtest/k6/runs.js` ($0).
- [ ] Grafana: error rate, queue depth and latency normal; `kubectl get scaledobject worker` shows `READY=True`.
- [ ] Compliance: a replay run's `compliance.json` shows the expected residency profile and gateway region.

Before the first production deploy in a region, run the `load` profile against the stack and record
results next to the targets in ARCHITECTURE §7.

## 2. Roll back

Application (no schema change involved):

```bash
$K rollout history deploy/api
$K rollout undo deploy/api && $K rollout undo deploy/worker && $K rollout undo deploy/web
$K rollout status deploy/api deploy/worker deploy/web
```

GitOps: revert the commit that changed the image digests; Argo CD syncs the previous state.
Compose: set `HORIZON_TAG` (or digest) back and `docker compose -f compose.yaml up -d`.

Schema changes are expand → migrate → contract across two releases, so the previous application
version always works on the current schema: rolling back the app never requires a down-migration.
If a migration itself is faulty: stop the rollout, restore from the point-in-time backup taken
before the release (managed PG PITR), and redeploy the previous version.

Gateway config (`litellm-config` ConfigMap is name-hashed, so a change rolls the gateway): revert the
file and re-apply; `$K rollout undo deploy/gateway` restores the previous ConfigMap reference.

## 3. Scale

| Need | Action |
|---|---|
| More run throughput | KEDA does it on `jobs` depth (queued + running ÷ concurrency). Raise the ceiling: `maxReplicaCount` in the ScaledObject (prod-gcc patch). Check provider rate limits and gateway budgets first: workers beyond provider capacity only queue at the gateway. |
| Per-worker concurrency | `HORIZON_WORKER_CONCURRENCY` in `horizon-config`; keep the KEDA `targetQueryValue` (worker.yaml) equal to it. |
| API | HPA min/max in `patches/scale.yaml`; watch open SSE streams per pod. |
| Emergency stop of new runs | `$K scale deploy/worker --replicas=0` after pausing KEDA: `$K annotate scaledobject worker autoscaling.keda.sh/paused-replicas=0 --overwrite`. Queued runs wait in the Postgres `jobs` table; in-flight runs drain for `HORIZON_WORKER_DRAIN_S` first. Resume: remove the annotation. |
| Compose | `docker compose -f compose.yaml up -d --scale worker=4 --scale api=3` (or `WORKER_REPLICAS`/`API_REPLICAS` in `.env`). |
| Database | vertical first; add PgBouncer, then read replicas (ARCHITECTURE §9). |

## 4. Rotate secrets

General rule: add the new value, roll the consumers, then revoke the old value. ExternalSecrets refresh
hourly; force it with `$K annotate externalsecret <name> force-sync=$(date +%s) --overwrite`, then
`$K rollout restart deploy/<consumers>`.

| Secret | Where | Procedure |
|---|---|---|
| Model provider keys (`DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `HUMAIN_*`, `FALCON_*`, `CORE42_*`, `OCI_GENAI_*`, `JAIS_*`) | `horizon-gateway` | create new key at the provider → update vault → force-sync → `rollout restart deploy/gateway` → revoke old key. Only the gateway holds these. |
| `LLM_GATEWAY_KEY` (virtual key used by api/worker) | `horizon-app` | generate a new virtual key in LiteLLM (`/key/generate`, same budget) → update vault → force-sync → restart api, worker → `/key/delete` the old one. |
| `LITELLM_MASTER_KEY` | `horizon-gateway` | update vault → restart gateway. Virtual keys remain valid. |
| `LITELLM_SALT_KEY` | `horizon-gateway` | **do not rotate casually**: it encrypts provider credentials stored in the LiteLLM DB. Only with LiteLLM's documented re-encryption procedure. |
| `HORIZON_API_KEYS` (per-tenant, `<tenant>:<sha256>`) | `horizon-app` | `uv run horizon apikey --tenant T` → append the new entry (`old,new`) → restart api → hand the raw key to the client (sent as `X-API-Key`) → remove the old entry → restart api. |
| `HORIZON_API_KEY` (console's own key) | `horizon-web` | mint a key for the console's tenant, add its entry to `HORIZON_API_KEYS` first, then update `horizon-web` and restart web, then remove the old entry. |
| `HORIZON_AUDIT_KEY` | `horizon-app` | rotating starts a new HMAC chain; record the rotation as an audit event and keep the old key in the vault (disabled, not deleted) so past chains stay verifiable. |
| Database passwords (`DATABASE_URL`) | `horizon-app`, `horizon-gateway` | managed PG dual-password or new role: create → update URL → restart api/worker (gateway for its DB); KEDA's TriggerAuthentication reads the same secret → drop the old credential. |
| Redis password | `horizon-app` (`REDIS_URL`), `horizon-gateway` (`REDIS_PASSWORD`) | managed cache supports two AUTH tokens: add → update → restart api, worker, gateway → remove the old token. |
| S3 keys | `horizon-app` | prefer workload identity; otherwise create new customer secret key → update → restart api/worker → delete old. |
| Console password | `horizon-web` | update → restart web. |
| Compose | `.env` | edit → `docker compose -f compose.yaml up -d` (recreates changed services). Postgres role passwords set at initdb must also be changed with `ALTER ROLE`. |

## 5. Upgrade the LLM gateway (LiteLLM)

LiteLLM's release pipeline was compromised twice in 2026 (PyPI in March, images and tags in October);
treat every upgrade as a supply-chain change.

1. Pick an LTS release and read its notes.
2. Verify the signature, then pin the digest:
   ```bash
   cosign verify \
     --certificate-identity https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main \
     --certificate-oidc-issuer https://token.actions.githubusercontent.com \
     ghcr.io/berriai/litellm-non_root:<version>
   crane digest ghcr.io/berriai/litellm-non_root:<version>
   ```
3. Mirror to the in-region registry, update `compose.yaml` and `deploy/k8s/base/gateway.yaml`
   (`tag@sha256:digest`), run the compose smoke, deploy to dev, then prod.
4. If the read-only root filesystem breaks startup (e.g. Prisma writing outside `/tmp` or
   `/app/.cache`), add an `emptyDir` for the path in the error rather than disabling
   `readOnlyRootFilesystem`.

## 6. Refresh the replay recording / quality baseline

The replay eval fails with `ReplayMiss` when prompts, evidence or models change: the recording no
longer covers the calls. In the same PR as the change:

```bash
HORIZON_LLM_MODE=refresh uv run horizon run      # live, costs ~$0.2-0.5, rewrites .cache/llm_cache.sqlite
make eval-replay                                 # must pass against eval/quality-baseline.json
```

Raise `eval/quality-baseline.json` when quality improves; lowering it requires a reviewer to agree in
the PR why.

## 7. Incident checklist

**First 5 minutes**
- [ ] Declare an incident, name an incident lead and a scribe; open a timeline.
- [ ] Impact: console down? runs failing? wrong residency? data exposure? Check Grafana (error rate,
      queue depth, run success), `$K get pods`, `$K get events --sort-by=.lastTimestamp | tail -30`.
- [ ] If client data may have left the region or been exposed: treat as a **personal-data breach**
      (go to "Data incidents").

**Stabilise**
- [ ] Recent change? Roll back (§2) before debugging.
- [ ] Model provider failing: `$K logs deploy/gateway --since=15m | grep -i -E "cooldown|fallback|429|5.."`;
      the gateway falls back per alias; if all in-region routes are down, runs fail closed — do **not**
      switch a `gcc` tenant to the global config to restore service.
- [ ] Runaway cost: pause workers (§3), check gateway spend (`/spend/logs`, budgets).
- [ ] Queue backlog: `kubectl get scaledobject worker`, Grafana `horizon_queue_depth`, and in SQL
      `SELECT status, count(*), min(run_after), max(attempts) FROM jobs WHERE status IN ('queued','running') GROUP BY 1;`
      Running jobs whose `lease_until` is in the past are re-claimed automatically; if they are not,
      workers are down or cannot reach Postgres (check `/healthz` on 9100 and `/readyz` on the API).
- [ ] Database: connections and locks; failover status in the cloud console; `/readyz` failures.
- [ ] SSE complaints: check edge/Gateway timeouts and that nothing buffers `text/event-stream`.

**Data incidents** (residency breach, leaked secret, unauthorised access)
- [ ] Contain: revoke the credential (§4), block the egress path (NetworkPolicy), pause workers.
- [ ] Preserve evidence: audit logs (`audit.jsonl` hash chain), gateway spend logs, cloud audit logs.
- [ ] Notify the DPO immediately. Regulators: KSA PDPL requires notifying SDAIA within 72 hours of
      becoming aware of a breach that may harm data subjects; UAE PDPL requires notifying the UAE Data
      Office without delay; DIFC/ADGM have their own regimes (see compliance.md §8 for the client's
      jurisdiction). Contractual client notification per the engagement terms.

**Close**
- [ ] Confirm recovery on dashboards and with a replay smoke run.
- [ ] Blameless post-incident review within 5 working days: timeline, contributing factors, actions
      with owners; add a regression test or alert for the failure mode, and update ARCHITECTURE §10.

## 8. Routine operations

| Task | Frequency | How |
|---|---|---|
| Restore test (PG PITR + bucket) into an isolated namespace | quarterly | restore → point a `dev` overlay at it → replay smoke |
| Dependency and base-image updates | weekly (Dependabot) | merge after CI (scan, replay eval) is green |
| Load test (`load` profile) | before major releases and region launches | §1.2 |
| Access review (console users, API keys, vault access) | quarterly | revoke unused keys |
| Audit-chain verification | monthly | `horizon audit verify <run>` or `GET /api/runs/{id}/audit/verify` for a sample of runs (compliance.md §5) |
