# Architecture: deployment, scaling and security

This document describes how Horizon RFP agents runs in production: the components, how a run moves
through them, where the trust boundaries are, how it scales from one team to a multi-tenant GCC
service, what fails and how we recover, and how client data stays in-country. Compliance rules
(routing policy, redaction, audit log, approvals, country obligations) are in
[compliance.md](compliance.md); design choices of the agents themselves are in
[decisions.md](decisions.md). Operations procedures are in [runbook.md](runbook.md).

Files referred to here:

| Concern | Files |
|---|---|
| Images | `Dockerfile` (api/worker/migrate), `web/Dockerfile`, `.dockerignore`, `deploy/docker/healthcheck.py` |
| Single host | `compose.yaml`, `compose.override.yaml` (dev), `deploy/caddy/Caddyfile`, `deploy/postgres/initdb/`, `deploy/litellm/`, `deploy/observability/` |
| Kubernetes | `deploy/k8s/base`, `deploy/k8s/overlays/dev`, `deploy/k8s/overlays/prod-gcc` |
| CI/CD | `.github/workflows/ci.yml`, `.github/workflows/images.yml`, `.github/dependabot.yml`, `scripts/ci/` |
| Quality gate | `eval/quality-baseline.json`, `scripts/ci/check_quality_gates.py` |
| Load test | `loadtest/k6/runs.js` |
| Make targets | `compose-up`, `compose-down`, `k8s-render`, `lint-infra`, `eval-replay`, `loadtest`, `tools` |

---

## 1. Components

```mermaid
flowchart LR
  user([Proposal owner<br/>browser]) -->|HTTPS| edge
  client([Machine client<br/>API key]) -->|HTTPS| edge
  subgraph edge_zone[Edge]
    edge[Reverse proxy<br/>Caddy / Gateway API]
  end
  subgraph app[Application tier - no internet egress]
    web[web<br/>Next.js standalone<br/>Basic auth, /api proxy]
    api[api x N<br/>FastAPI: runs, status, SSE]
    worker[worker x N<br/>LangGraph pipeline<br/>Research - Strategy - QA]
    migrate[[migrate Job<br/>horizon migrate]]
  end
  subgraph data[Data tier - private]
    pg[(PostgreSQL + pgvector<br/>runs, tenants, jobs queue,<br/>checkpoints, knowledge base)]
    redis[(Redis / Valkey<br/>live event fan-out)]
    s3[(S3-compatible object store<br/>decks, traces, events)]
  end
  subgraph llm[Model egress - the only path out]
    gw[LLM gateway<br/>LiteLLM: aliases, fallbacks,<br/>budgets, no prompt logging]
  end
  providers([Model providers<br/>global: DeepSeek, Gemini<br/>gcc: HUMAIN, Falcon, Core42, OCI GenAI])
  edge -->|console host| web
  edge -->|api host, /api only| api
  web -->|/api/* rewrite| api
  api --> pg & redis & s3
  worker --> pg & redis & s3
  api -.enqueue job.-> pg
  pg -.claim job: SKIP LOCKED.-> worker
  worker -->|horizon-role alias| gw
  api -->|revision preview| gw
  gw --> providers
  gw --> pg
  gw --> redis
  migrate --> pg
```

| Component | Image / tech | Scales on | State |
|---|---|---|---|
| Reverse proxy | Caddy 2.11 (compose) / Gateway API (k8s) | connections | certificates only |
| `web` | `horizon-web` (Next.js 16 standalone, Node 24 alpine, uid 1000) | replicas behind LB | none |
| `api` | `horizon-api` → `horizon api --graceful-timeout 30` | HPA on CPU (2→10/12) | none (stateless) |
| `worker` | `horizon-api` → `horizon worker --concurrency N --metrics-port 9100` | KEDA `postgresql` scaler on the `jobs` table (1→20/30) | in-flight runs only (checkpointed in Postgres) |
| `migrate` | `horizon-api` → `horizon migrate` (Alembic + LangGraph checkpoint tables, idempotent) | one Job per release | — |
| `gateway` | LiteLLM LTS, `litellm-non_root` pinned by digest | replicas (3 in prod) | spend in Postgres, cooldowns in Redis |
| Postgres | pgvector 0.8 on PG 18 (dev) / managed PG with `vector` (prod) | vertical, then read replicas | system of record, run queue, graph checkpoints |
| Redis | Valkey 8 (BSD) / managed Valkey | vertical | live event fan-out only (re-creatable) |
| Object store | SeaweedFS (dev) / S3, OCI Object Storage S3 API (prod) | managed | artefacts |

One Python image serves three roles so that api, worker and migrate always run the same code and
dependency set ([uv Docker guide][uv-docker]); the command selects the role.

## 2. Run lifecycle

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser (web console)
  participant W as web (Next.js)
  participant A as api
  participant P as Postgres (runs, jobs, checkpoints)
  participant K as worker
  participant G as LLM gateway
  participant R as Redis (event fan-out)
  participant S as Object store
  B->>W: POST /api/runs {mode} (+ Basic auth)
  W->>A: /api/* rewrite, X-API-Key added by the console proxy
  A->>P: insert run + job (status queued, run_after now) in one transaction
  A-->>B: 202 {id, status: queued}
  B->>W: GET /api/runs/{id}/events (SSE)
  W->>A: proxied, unbuffered
  K->>P: claim: SELECT ... FOR UPDATE SKIP LOCKED, set running + lease_until
  loop each graph node (research, strategy, QA rounds)
    K->>G: chat completion, alias horizon-<role>
    G-->>K: response (fallback / cooldown inside the gateway)
    K->>P: LangGraph checkpoint, renew lease
    K->>R: publish run event (seq n)
    R-->>A: subscriber receives event
    A-->>B: id: n / event / data
  end
  K->>S: deck.pptx, trace.html, events.jsonl, *.json
  K->>P: job done; run succeeded / awaiting_approval / failed / cancelled
  A-->>B: event: eof
  Note over B,A: reconnect resumes with Last-Event-ID from any api replica
```

Properties the deployment relies on:

- **Runs are jobs.** The API answers `202` at once; work happens on workers, so a slow model never
  holds an HTTP request and API latency is independent of run load. The local load test in §7 shows
  why: with the pipeline inside the API process, read latency degrades as runs execute.
- **A Postgres table is the queue.** Jobs live in the `jobs` table next to the runs they belong to, so
  enqueueing is transactional with run creation and there is no second system to keep consistent.
  Workers claim with `SELECT … FOR UPDATE SKIP LOCKED`, the standard pattern for concurrent queue
  consumers on Postgres ([PostgreSQL SELECT, locking clause][pg-skip-locked]). `HORIZON_QUEUE=db` is the
  default whenever `DATABASE_URL` is set (`inline` runs in the API process for local development).
- **At-least-once execution with resume.** A claimed job carries `lease_until`
  (`HORIZON_JOB_LEASE_S`, renewed while running). If a worker dies, the lease lapses and another
  worker claims the job; it resumes from the last LangGraph checkpoint in Postgres rather than
  starting over. Failed attempts are retried with backoff up to `HORIZON_JOB_MAX_ATTEMPTS`.
- **Graceful drain.** On SIGTERM a worker stops claiming and gives in-flight runs
  `HORIZON_WORKER_DRAIN_S` to finish (the pod grace period is longer), then releases them.
- **Any API replica can serve any stream.** Events fan out through Redis and are persisted; a client
  that reconnects to a different replica resumes from `Last-Event-ID`. No sticky sessions.
- **Cancellation** is cooperative: the run stops at the next graph node and ends `cancelled`.
- **Human approval** (`HORIZON_REQUIRE_APPROVAL=1`, default in compose and prod) ends client runs in
  `awaiting_approval`; the deck is not downloadable until a named reviewer approves
  ([compliance.md §7](compliance.md)).

## 3. Data flow and trust boundaries

```mermaid
flowchart TB
  subgraph TB0[Untrusted: internet]
    U[Browser / API client]
    RFP[/Client RFP text,<br/>revision requests/]
  end
  subgraph TB1[Boundary 1: edge - TLS, host routing, size limits]
    E[Caddy / Gateway API]
  end
  subgraph TB2[Boundary 2: application namespace - authenticated, default-deny network]
    WEB[web: Basic auth]
    API[api: API keys]
    WK[worker]
  end
  subgraph TB3[Boundary 3: data - private endpoints, encryption at rest]
    DB[(Postgres)]
    R[(Redis)]
    O[(Object store)]
  end
  subgraph TB4[Boundary 4: model egress - residency policy + gateway]
    GW[LLM gateway]
  end
  subgraph TB5[Third party: model providers]
    M[In-region or global models]
  end
  U --> E --> WEB --> API
  E --> API
  RFP -. untrusted content .-> API
  API --> WK
  WK -- redacted prompts, role alias --> GW --> M
  API & WK --> DB & R & O
  M -. untrusted output: schema-validated, numbers from code, quotes string-matched .-> WK
```

| Boundary | What crosses | Controls |
|---|---|---|
| 1 Internet → edge | HTTPS requests | TLS (ACME), only named hosts served, body ≤ 20 MB, security headers, `/metrics` not routed |
| 2 Edge → app | authenticated requests | console: HTTP Basic (`ACCESS_PASSWORD`), its proxy adds the console's own `X-API-Key`; API host: `X-API-Key` checked against `HORIZON_API_KEYS` (`<tenant>:<sha256>` entries, hashes only), which also sets the tenant; NetworkPolicy allows only edge → web/api and web → api |
| 2 Content | RFP text and revision wording are **data**, possibly hostile | typed `RequirementDiff` confirmed by a person; models never edit the RFP; output schemas validated; numbers only from code (decision #2); quotes string-matched (decision #3) — the OWASP LLM01/LLM05 controls ([OWASP LLM Top 10][owasp-llm]) |
| 3 App → data | SQL, queue, artefacts | per-workload credentials, private endpoints only, TLS to managed services, encryption at rest with customer-managed keys in prod |
| 4 App → models | prompts after classification and redaction | the app has **no internet route**; only the gateway can egress, and in `prod-gcc` only to in-region provider ranges; residency policy enforced in code before the call ([compliance.md §3](compliance.md)); `turn_off_message_logging` in the gateway |
| 5 Provider | inference | no-training contracts required for `gcc` (`LLM_GATEWAY_TRAINING=false`); per-alias and global budgets |

## 4. Deployment on a single host (docker compose)

`compose.yaml` is production-shaped; `compose.override.yaml` adds developer conveniences and is merged
automatically, so servers run `docker compose -f compose.yaml up -d`.

- **Networks.** `public` (proxy only, the only published ports 80/443), `frontend` (internal: proxy,
  web, api, grafana), `backend` (internal: api, worker, data, gateway), `egress` (gateway only).
  Docker `internal: true` networks have no route out, so a compromised worker cannot reach the
  internet or a model provider except through the gateway.
- **Hardening.** `read_only` root filesystems with tmpfs for `/tmp`, `cap_drop: ALL`,
  `no-new-privileges`, non-root users, log rotation, resource limits, healthchecks on every service,
  dependency ordering on health (`migrate` and `bucket-init` complete before api/worker start).
- **Data.** Postgres 18 + pgvector; `initdb/10-horizon.sh` creates separate `horizon` and `litellm`
  roles and databases and the `vector` extension as superuser (pgvector is not a trusted extension, so
  the app role cannot create it). Valkey (AOF, `noeviction`) carries live event fan-out and gateway state; the queue is in Postgres.
- **Object store.** SeaweedFS (Apache-2.0) instead of MinIO: MinIO stopped publishing community
  images in October 2025 and archived the repository in 2026 ([Docker on MinIO EOL][minio-eol]).
  The app only speaks S3, so production uses the cloud's in-region object storage.
- **SSE through the proxy.** Caddy flushes `text/event-stream` per write and upstream timeouts default
  to none ([Caddy reverse_proxy][caddy-rp]); compression uses an allow-list of content types so the
  event stream is never buffered (the reason `next.config.ts` has `compress: false`).
- **Observability profile** (`--profile observability`): OTel Collector (drops `gen_ai` prompt and
  completion attributes as defence in depth), Prometheus (scrapes api/worker `/metrics` via Docker DNS
  and accepts OTLP), Grafana with a provisioned starter dashboard (queue depth, runs in flight,
  success rate, spend, API latency, run duration, LLM calls by role, gate failures, SSE streams).
  Langfuse was considered for LLM tracing; v3 needs ClickHouse, Redis and S3 of its own, which is
  more than a starter stack should carry. It is a drop-in OTLP destination later.

## 5. Deployment on Kubernetes

Kustomize base + two overlays. Rendered and validated with `make k8s-render lint-infra`.

| Object | Choice | Why |
|---|---|---|
| Deployments | api, worker, web, gateway; `maxUnavailable: 0` rollouts, `preStop` sleep, topology spread across zones | zero-downtime rollouts; endpoints drain before SIGTERM ([lifecycle hooks][k8s-hooks]) |
| HPA (api) | CPU 65%, fast scale-up, 5-min scale-down stabilisation | API is stateless and I/O-bound ([HPA][k8s-hpa]) |
| KEDA ScaledObject (worker) | `postgresql` scaler: `count(*)` of ready queued plus running jobs, `targetQueryValue` = worker concurrency, auth from the DB secret via TriggerAuthentication, slow scale-down | scale on work, not CPU (LLM-bound workers idle on CPU while busy); counting running jobs keeps busy workers from being scaled away ([KEDA postgresql scaler][keda-pg]) |
| PDBs | `maxUnavailable: 1` + `unhealthyPodEvictionPolicy: AlwaysAllow` | node drains never take a whole tier down, and stuck pods do not block drains ([PDB][k8s-pdb]) |
| NetworkPolicies | default deny ingress+egress, DNS allowed, then one policy per workload for exactly the flows in §3 | zero-trust pod networking ([NetworkPolicy][k8s-np]) |
| Pod security | namespace enforces PSS `restricted`; `runAsNonRoot`, numeric UIDs, `seccompProfile: RuntimeDefault`, `readOnlyRootFilesystem`, drop ALL capabilities, no SA token | [Pod Security Standards][k8s-pss]; checked by `scripts/ci/check_k8s_policy.py` |
| Secrets | `ExternalSecret` (external-secrets.io/v1) from a `ClusterSecretStore`; nothing secret in Git | [External Secrets Operator][eso] |
| Migrations | `migrate` Job, Argo CD `PreSync` hook annotations; runbook for plain kubectl | schema changes are expand → migrate → contract, so old and new pods coexist |
| Ingress | base: generic Ingress (class set per cluster); prod-gcc: Gateway API `HTTPRoute` with no request timeout for SSE | ingress-nginx was retired in March 2026 ([Kubernetes blog][ingress-nginx]); Gateway API is the successor ([Gateway API][gateway-api]) |
| Read-only root + replay cache | init container copies the recorded responses (`.cache/llm_cache.sqlite`) into an `emptyDir` | SQLite needs a writable directory; the image stays immutable |

**Overlays.** `dev` adds in-cluster Postgres (pgvector), Valkey, SeaweedFS and a bucket Job, uses a
`secretGenerator` with dev-only placeholder values instead of ExternalSecrets, runs in replay mode
and lets workers scale to zero. `prod-gcc` is described in §8.

**Helm: not adopted.** The consensus guidance is Kustomize overlays for an organisation's own
application across its environments, Helm for packaging an application for others to install
([IBM][helm-vs-kustomize-ibm], [Baeldung][helm-vs-kustomize-baeldung]). Today we deploy our own
service to our own clusters, so a chart would be a second source of truth. That changes if we
install Horizon into **client tenancies** (a likely GCC requirement for sovereign deployments): then
a chart with a values schema is the right artefact, generated from the same base.

## 6. Security model

- **Identity and access.** People: console Basic auth today; production should move to the client's
  IdP (OIDC at the edge or in Next.js). Machines: per-tenant API keys sent as `X-API-Key`; only their
  SHA-256 is configured (`HORIZON_API_KEYS`), minted with `horizon apikey --tenant T`, rotated via the
  secret store. Per-tenant admission control: `HORIZON_TENANT_MAX_CONCURRENT_RUNS` and
  `HORIZON_TENANT_DAILY_BUDGET_USD` (429 when exceeded). Workloads: one ServiceAccount each, no token mounted, cloud access
  by workload identity (OKE/EKS/AKS) rather than static keys where the service supports it.
  The app reaches the gateway with a LiteLLM **virtual key** that has its own budget; the master key
  stays in the gateway.
- **Network.** Default-deny everywhere; the gateway is the only workload with egress and, in
  `prod-gcc`, only to in-region provider ranges. Data services are reachable only over private
  endpoints.
- **Secrets.** Never in Git or images (`.dockerignore` is an allow-list; the Next.js build deletes
  copied `.env` files). Compose reads a local `.env`; Kubernetes uses ExternalSecrets with hourly
  refresh. Rotation procedure in the runbook.
- **Data protection.** Classification and redaction before any model call, hash-chained audit log
  keyed by `HORIZON_AUDIT_KEY`, no prompt bodies in gateway logs or spend logs, OTel redaction of
  `gen_ai.*` content attributes, encryption at rest with customer-managed keys, object store
  versioning for artefacts.
- **Supply chain.** Base images pinned by tag *and* digest; LiteLLM pinned by digest to the LTS
  release because floating LiteLLM tags were hijacked in October 2026 ([LiteLLM incident][litellm-incident]);
  GitHub Actions pinned to commit SHAs ([GitHub hardening guide][gh-hardening]); CI tools downloaded
  from official releases and verified against recorded SHA-256 (`scripts/ci/install-tools.sh`);
  Trivy installed that way rather than through `trivy-action`, whose tags were tampered with in
  March 2026; images scanned (fixable HIGH/CRITICAL fail the build), CycloneDX SBOM per image, and
  pushed with BuildKit SBOM and `mode=max` provenance attestations ([Docker attestations][docker-attest],
  [SLSA][slsa]); `pip-audit` on the lockfile, `npm audit`, dependency review on PRs, Dependabot for
  every pinned ecosystem.

## 7. Capacity, load-test targets and measurements

**Workload model.** A live run takes about 2 minutes, makes ~30 model calls and costs $0.14–0.45
(README). It is bound by model latency and provider rate limits, not by our CPU.

| Scale | Proposals/day | Peak concurrent runs | Notes |
|---|---|---|---|
| 1x (one practice) | ~20 | 5 | one host or the smallest cluster |
| 10x (firm-wide) | ~200 | 30 | multi-replica, managed data services |
| 100x (multi-tenant service across the GCC) | ~2,000 | 200+ | provider capacity becomes the constraint (see §9) |

**Targets** (thresholds in `loadtest/k6/runs.js`, replay mode so tests cost $0):

| Metric | Target |
|---|---|
| HTTP error rate | < 1% |
| Read endpoints (health, config, run list) p95 / p99 | < 300 ms / < 800 ms |
| `POST /api/runs` p95 | < 500 ms (enqueue only) |
| `GET /api/runs/{id}` p95 | < 300 ms |
| SSE time to first event p95 | < 1 s |
| Run completion p95 (replay) | < 60 s smoke, < 90 s under load |
| Runs succeeded / SSE streams reaching `eof` | > 99% |

Profiles: `smoke` (CI), `load` (2 runs/s ≈ 7,200 runs/hour of replay + 50 reads/s for 9 min, well
above 10x), `stress` (ramps to 20 runs/s to find the knee), `soak` (2 h).

**Measured here** (laptop, current single-process `horizon serve`, replay mode, smoke profile, before
the api/worker split): 100% runs succeeded and 100% streams reached `eof`; create p95 227 ms, read p95
110 ms, status p95 22 ms, SSE first event p95 13 ms, run completion p95 24 s. A first attempt at one
run per second pushed read p95 to 350 ms and create p95 to 565 ms because the pipeline shared the
API process — the reason the runtime moves runs to separate workers. These numbers are a baseline,
not a capacity statement; the `load` profile must be run against the deployed stack.

## 8. GCC data-residency topology

Goal: client data, prompts, model outputs, logs and backups stay in the client's country (KSA PDPL and
SDAIA rules are the strictest; UAE PDPL and DIFC/ADGM regimes are covered in
[compliance.md §8](compliance.md)).

```mermaid
flowchart TB
  subgraph KSA[Kingdom of Saudi Arabia]
    subgraph RUH[OCI me-riyadh-1 - primary]
      direction TB
      LB[OCI Load Balancer + Gateway API]
      subgraph OKE[OKE cluster - node pool data-residency=gcc, 3 fault domains]
        W2[web]:::app
        A2[api x3]:::app
        K2[workers - KEDA]:::app
        G2[LiteLLM gateway x3]:::app
      end
      PG2[(OCI Database with PostgreSQL<br/>pgvector, HA)]
      RC2[(OCI Cache - Valkey, TLS)]
      OS2[(Object Storage<br/>S3 compatibility API, CMK)]
      V2[OCI Vault]
      GENAI[OCI Generative AI<br/>gpt-oss, in-region]
    end
    subgraph JED[OCI me-jeddah-1 - DR]
      PGR[(PG standby / backups)]
      OSR[(replicated bucket)]
    end
    HUMAIN[HUMAIN endpoints<br/>gpt-oss, region SA]
    FALCON[Falcon Arabic<br/>KSA tenancy, region SA]
  end
  LB --> W2 & A2
  A2 & K2 --> PG2 & RC2 & OS2
  G2 --> HUMAIN & FALCON & GENAI
  PG2 -. async replication .-> PGR
  OS2 -. replication .-> OSR
  V2 -. ExternalSecrets .-> OKE
  classDef app fill:#eef,stroke:#88a
```

The `prod-gcc` overlay encodes this:

- `HORIZON_RESIDENCY=gcc` (or `gcc-sa` once all processing must stay in the Kingdom), approvals on,
  and the gateway declaration `LLM_GATEWAY_REGION=SA`, `LLM_GATEWAY_TRAINING=false`,
  `LLM_GATEWAY_MAX_CLASS=personal`, matching `deploy/litellm/config.gcc.yaml`, whose aliases all
  resolve to SA endpoints with no out-of-region fallback.
- Required node affinity on `topology.kubernetes.io/region`, a dedicated `app` node pool and the
  `data-residency=gcc` node label; tolerations for the dedicated pool; spread across fault domains
  (Riyadh is a single-availability-domain region).
- `data-residency`, `data-residency.horizon.io/country`, `data-classification` labels on every object
  and pod template, and region annotations, for admission policies (Kyverno/Gatekeeper), audit and
  cost reporting.
- Gateway egress limited to in-region provider CIDRs; no public-internet egress rule.
- Images pulled from an in-region registry mirror (OCIR); secrets from OCI Vault through ESO with
  workload identity.

**Equivalent regions** (same overlay, values marked `REGION` / `ENDPOINT`):

| Country | Cloud region | Kubernetes | Postgres + pgvector | Cache | Object store (S3 API) | In-region models |
|---|---|---|---|---|---|---|
| KSA | OCI Riyadh `me-riyadh-1`, Jeddah `me-jeddah-1` ([OCI regions][oci-regions]) | OKE | OCI Database with PostgreSQL | OCI Cache | Object Storage S3 compatibility | OCI Generative AI in Riyadh ([OCI GenAI regions][oci-genai]), HUMAIN, Falcon |
| UAE | AWS `me-central-1` ([AWS regions][aws-regions]) | EKS | RDS PostgreSQL | ElastiCache for Valkey | S3 | Core42, Jais tenancy (set `LLM_GATEWAY_REGION=AE`) |
| UAE | Azure UAE North ([Azure AZ regions][azure-az]) | AKS | PostgreSQL Flexible Server (`vector`) | Azure Managed Redis | **no native S3 API**: needs an S3 layer or an object-store adapter in the app | Core42 (Azure-hosted) |
| UAE | OCI Abu Dhabi `me-abudhabi-1`, Dubai `me-dubai-1` | OKE | OCI Database with PostgreSQL | OCI Cache | Object Storage S3 compatibility | OCI GenAI where offered, Core42 |

Backups and DR stay in the same country (Riyadh ↔ Jeddah, Abu Dhabi ↔ Dubai). Observability data
(logs, traces, metrics) is client data too and is stored in-region; SaaS observability outside the
region is not used in `prod-gcc`.

## 9. Scaling plan: 1x → 10x → 100x

| | 1x | 10x | 100x |
|---|---|---|---|
| Topology | compose on one VM, or `dev`-sized cluster | one in-region cluster per country, managed PG/Redis/S3 | one cluster per country/region (cell), tenants pinned to a cell by residency |
| API | 2 replicas | HPA 3–12 | HPA plus KEDA on open SSE streams / RPS; SSE fan-out from Redis pub/sub |
| Workers | 2 × concurrency 2 | KEDA 2–30 on `jobs` depth | per-tenant fairness in the claim query (or priority lanes) on top of the existing per-tenant concurrency cap; admission control on provider TPM |
| Queue | Postgres `jobs` table, `SKIP LOCKED` | same; the partial index `ix_jobs_ready` keeps claims proportional to the backlog; prune finished jobs | a Postgres queue comfortably handles thousands of claims per second, far above 2,000 runs/day, so the queue technology does not change for throughput. **Temporal** for durable execution once runs become long-running, multi-step and human-in-the-loop across days (approvals, revisions): retries, timers and resumable state per node instead of re-running from the replay cache ([Temporal docs][temporal]). Kafka only if we need a durable event log shared by many independent consumers (analytics, billing, search indexing) at high throughput; a per-run event stream of a few hundred events does not justify it ([Kafka docs][kafka]) |
| Postgres | single instance | HA primary + standby, PgBouncer transaction pooling ([PgBouncer][pgbouncer]) | read replicas for run history and console reads ([hot standby][pg-hot-standby]); time-based partitioning of events/audit tables ([partitioning][pg-partitioning]); pgvector HNSW indexes per tenant; tenants sharded by cell |
| Object store | single bucket | lifecycle rules, versioning | per-tenant prefixes/buckets with per-tenant keys |
| LLM capacity | pay-as-you-go | gateway budgets and per-provider limits, multiple deployments per alias | provisioned throughput / dedicated capacity with in-region providers; 2,000 runs/day × ~300k tokens ≈ 600M tokens/day, peaks of tens of millions of tokens/minute exceed default rate limits, so capacity contracts and load shedding ([Google SRE: handling overload][sre-overload]) come before more workers |
| Multi-region | — | DR in a second in-country region | active-active per country is unnecessary: tenants are country-bound by residency; each cell is independent |
| Observability | compose profile | managed Prometheus/Grafana in-region, SLOs and alerts | per-tenant SLOs, cost per proposal, OTel GenAI spans ([semantic conventions][otel-genai]) |

## 10. Failure modes and mitigations

| Failure | Effect | Mitigation |
|---|---|---|
| Model provider outage or 429s | run stalls | gateway cooldown + fallback per alias (judge stays in its family), Horizon retries with circuit breaker, per-run budget, run fails cleanly and is retryable |
| Out-of-region fallback | residency breach | `config.gcc.yaml` contains no out-of-region deployment; router enforces policy in code; gateway egress NetworkPolicy blocks other destinations |
| Worker crash / node drain mid-run | run interrupted | lease lapses → another worker claims the job and resumes from the last Postgres checkpoint; drain on SIGTERM (540 s) inside a 600 s grace period; PDB; slow KEDA scale-down |
| API pod restart | SSE streams drop | clients reconnect with `Last-Event-ID` to any replica; `preStop` drain; PDB |
| Redis loss | live SSE fan-out stops | queue and run state are in Postgres, so no run is lost; `/readyz` reports `events` failing; events are persisted, so clients catch up from `Last-Event-ID` once Redis is back; managed HA |
| Queue backlog / stuck jobs | slow starts | KEDA scales on depth; expired leases are re-claimed; `max(horizon_queue_depth)` alert; jobs past `HORIZON_JOB_MAX_ATTEMPTS` end `failed` |
| Postgres failover | brief write errors | managed HA, `/readyz` takes pods out of rotation without restarts, idempotent run creation |
| Bad release | errors / quality regression | replay eval gate in CI, image scan, rolling update with `maxUnavailable: 0`, `kubectl rollout undo` (runbook), migrations backward compatible |
| Quality regression from prompt/model change | worse decks | replay eval fails the PR; baseline only lowered by reviewed change. Note: a prompt change also invalidates the recorded cache; the recording must be refreshed (`horizon` refresh mode) in the same PR |
| Cost runaway | budget overrun | per-run hard budget in the app, per-alias and global budgets in the gateway, per-provider daily limits |
| Secret leak | credential abuse | ExternalSecrets rotation, short-lived workload identity, LiteLLM virtual keys revocable without touching the master key |
| Prompt injection in an RFP | manipulated output | content treated as data, typed diffs confirmed by people, schema validation, code-owned numbers, quote matching, human approval before release |
| Supply-chain compromise (images, actions, LiteLLM) | malicious code | digest/SHA pinning, checksum-verified tools, scans, SBOMs, provenance, cosign verification before gateway upgrades |

## 11. Runtime contract the deployment is built against

From `src/horizon_rfp_agents/runtime/` (merged `feat/runtime`):

| Area | Contract |
|---|---|
| Commands | `horizon api --host 0.0.0.0 --port 8000 --graceful-timeout 30`; `horizon worker --concurrency N --metrics-port 9100`; `horizon migrate` (idempotent; Alembic schema and LangGraph checkpoint tables); `horizon apikey --tenant T` |
| Probes | api: `/healthz` (no dependencies), `/readyz` (DB schema at head, queue, object store, event fan-out; 503 on failure), `/metrics` on 8000. worker: `/healthz`, `/metrics` on 9100. Image healthcheck port via `HEALTHCHECK_PORT` |
| Queue | `HORIZON_QUEUE=inline\|db` (default `db` when `DATABASE_URL` is set); Postgres `jobs` table (`status`, `run_after` epoch, `lease_until`), claims with `FOR UPDATE SKIP LOCKED`; `HORIZON_JOB_LEASE_S`, `HORIZON_JOB_MAX_ATTEMPTS`, `HORIZON_JOB_BACKOFF_S` |
| Worker | `HORIZON_WORKER_CONCURRENCY`, `HORIZON_WORKER_DRAIN_S`, `HORIZON_WORKER_METRICS_PORT` |
| Data | `DATABASE_URL` as a plain `postgresql://` URL (the app pins psycopg 3; KEDA reads the same URL); `REDIS_URL` for event fan-out only; `OBJECT_STORE=local\|s3`, `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_PREFIX`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` |
| Auth | `X-API-Key: <raw key>`; `HORIZON_API_KEYS=<tenant>:<sha256hex>,…`; the web proxy forwards `HORIZON_API_KEY`; `/`, `/healthz`, `/readyz`, `/metrics`, `/api/health` are open (so `/metrics` is blocked at the edge and by NetworkPolicy) |
| Run status | `queued`, `running`, `succeeded`, `failed`, `cancelled`, `awaiting_approval`, `rejected` |
| Metrics | `horizon_runs{status}`, `horizon_queue_depth{state}` (scrape-time gauges from the DB: identical on every replica, aggregate with `max`), `horizon_runs_finished_total`, `horizon_run_duration_seconds`, `horizon_run_retries_total`, `horizon_llm_calls_total`, `horizon_llm_tokens_total`, `horizon_llm_cost_usd_total`, `horizon_llm_list_cost_usd_total`, `horizon_gate_results_total`, `horizon_graph_node_duration_seconds` — all on the starter dashboard |
| Observability | `LOG_FORMAT=json`, `OTEL_EXPORTER_OTLP_ENDPOINT` |

Deployment-side choices that follow from it:

- `config.py` resolves `data/` and `.cache/` from the source tree, so the image installs the project
  editable at `/app/src`; `runs/` and `.cache/` are writable volumes.
- The web image bakes `API_ORIGIN=http://api:8000` at build time (Next.js resolves rewrites during
  `next build`), which matches both the compose service and the Kubernetes Service named `api`.
- The web probes use `/favicon.ico`, which the console's auth proxy does not match, so probes need no
  credentials.
- Load tests use one key per tenant or a raised `HORIZON_TENANT_MAX_CONCURRENT_RUNS`; otherwise the
  per-tenant cap (default 4) answers 429 by design.

## 12. What was validated here, and what was not run

Validated on this machine (no Docker daemon, no Kubernetes):

| Check | Tool | Result |
|---|---|---|
| Dockerfiles lint | hadolint 2.15.1 | clean |
| Dockerfile misconfiguration | trivy 0.77 `config` | 0 findings |
| Compose files resolve (base, override, observability profile) | docker compose v5.8.1 `config -q` (binary only) | valid |
| Caddyfile | caddy 2.11.9 `validate`, `fmt` | valid |
| YAML style | yamllint | clean |
| Kustomize renders | kustomize 5.8.3, all three targets | 36 / 47 / 40 objects |
| Kubernetes schemas incl. CRDs (KEDA, ESO, Gateway API) | kubeconform 0.8.0 `-strict`, k8s 1.34 + CRDs catalog | all valid |
| Pod hardening policy | `scripts/ci/check_k8s_policy.py` | all workloads pass |
| Workflows | actionlint 1.7.12 | clean |
| Web standalone build | `next build` with `output: "standalone"`, `node server.js` smoke, rewrite baked to `http://api:8000` | ok |
| Replay eval gate | `check_quality_gates.py` on a fresh replay (pass) and on a tampered run (fails, exit 1) | ok (before merging main, see below) |
| Load test | k6 2.4.0 smoke profile against a local replay API (pre-runtime single process) | all thresholds met (§7) |
| Dependency audit | pip-audit on the lockfile, npm audit (prod deps) | no known vulnerabilities |

All tool binaries were downloaded from official GitHub releases and verified against the projects'
checksum files.

**Not run here:** image builds and Trivy image scans (no Docker daemon), the compose stack itself,
any Kubernetes apply (no cluster, KEDA, ESO or Gateway API controller), the LiteLLM configs inside
LiteLLM (not installed locally on purpose, given the 2026 LiteLLM supply-chain incidents), the
gateway with a read-only root filesystem, SeaweedFS's env-based S3 credentials and `/healthz`
endpoint, the KEDA `postgresql` query against a live database, and the CI workflows on GitHub. The
`compose-smoke` job in `images.yml` covers the first three.

**Found while validating (main at e969731):** `horizon replay` fails with
`ReplayMiss: research/issue_tree`, and 8 tests that replay the recorded run fail
(`test_compliance` recorded-run test and 7 in `test_runtime_runs.py` / `test_runtime_postgres.py`):
the recorded responses no longer match the changed prompts/evidence. The replay eval job fails until
the recording is refreshed (runbook §6) — the gate doing its work. mypy reports 74 errors; the CI
budget is set to that number so it can only go down.

## Sources

- [uv: Using uv in Docker](https://docs.astral.sh/uv/guides/integration/docker/)
- [Caddy: reverse_proxy directive](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
- [Docker: MinIO end of life](https://www.docker.com/blog/minio-end-of-life-how-to-stay-patched-and-audit-ready-with-docker-els/)
- [PostgreSQL: SELECT, the locking clause (SKIP LOCKED)](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE)
- [KEDA: PostgreSQL scaler](https://keda.sh/docs/latest/scalers/postgresql/)
- [Kubernetes: Horizontal Pod Autoscaling](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)
- [Kubernetes: PodDisruptionBudget](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)
- [Kubernetes: Network Policies](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
- [Kubernetes: Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/)
- [Kubernetes: Container lifecycle hooks](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/)
- [External Secrets Operator](https://external-secrets.io/latest/)
- [Kubernetes blog: Ingress NGINX retirement](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/)
- [Kubernetes Gateway API](https://gateway-api.sigs.k8s.io/)
- [IBM: Kustomize vs Helm](https://www.ibm.com/think/insights/kustomize-vs-helm)
- [Baeldung: Helm vs Kustomize](https://www.baeldung.com/ops/kubernetes-helm-vs-kustomize)
- [OWASP Top 10 for LLM applications](https://genai.owasp.org/llm-top-10/)
- [LiteLLM: security incident, 21 Oct 2026](https://docs.litellm.ai/blog/security-incident-oct-21-2026)
- [GitHub: Security hardening for GitHub Actions](https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions)
- [Docker: Build attestations](https://docs.docker.com/build/metadata/attestations/)
- [SLSA framework](https://slsa.dev/)
- [Temporal documentation](https://docs.temporal.io/)
- [Apache Kafka documentation](https://kafka.apache.org/documentation/)
- [PgBouncer](https://www.pgbouncer.org/)
- [PostgreSQL: Hot standby](https://www.postgresql.org/docs/current/hot-standby.html)
- [PostgreSQL: Table partitioning](https://www.postgresql.org/docs/current/ddl-partitioning.html)
- [Google SRE book: Handling overload](https://sre.google/sre-book/handling-overload/)
- [OpenTelemetry: GenAI semantic conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/)
- [Oracle: OCI regions](https://docs.oracle.com/iaas/Content/General/Concepts/regions.htm)
- [Oracle: OCI Generative AI regions](https://docs.oracle.com/iaas/Content/generative-ai/regions.htm)
- [AWS: Regions and AZs](https://aws.amazon.com/about-aws/global-infrastructure/regions_az/)
- [Microsoft: Azure regions with availability zones](https://learn.microsoft.com/en-us/azure/reliability/availability-zones-region-support)
- [Next.js standalone output](https://nextjs.org/docs/app/api-reference/config/next-config-js/output)
- [LiteLLM reliability](https://docs.litellm.ai/docs/proxy/reliability)
- [LiteLLM budgets](https://docs.litellm.ai/docs/proxy/provider_budget_routing)
- [pgvector](https://github.com/pgvector/pgvector)

[uv-docker]: https://docs.astral.sh/uv/guides/integration/docker/
[caddy-rp]: https://caddyserver.com/docs/caddyfile/directives/reverse_proxy
[minio-eol]: https://www.docker.com/blog/minio-end-of-life-how-to-stay-patched-and-audit-ready-with-docker-els/
[pg-skip-locked]: https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE
[keda-pg]: https://keda.sh/docs/latest/scalers/postgresql/
[k8s-hpa]: https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/
[k8s-pdb]: https://kubernetes.io/docs/tasks/run-application/configure-pdb/
[k8s-np]: https://kubernetes.io/docs/concepts/services-networking/network-policies/
[k8s-pss]: https://kubernetes.io/docs/concepts/security/pod-security-standards/
[k8s-hooks]: https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/
[eso]: https://external-secrets.io/latest/
[ingress-nginx]: https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/
[gateway-api]: https://gateway-api.sigs.k8s.io/
[helm-vs-kustomize-ibm]: https://www.ibm.com/think/insights/kustomize-vs-helm
[helm-vs-kustomize-baeldung]: https://www.baeldung.com/ops/kubernetes-helm-vs-kustomize
[owasp-llm]: https://genai.owasp.org/llm-top-10/
[litellm-incident]: https://docs.litellm.ai/blog/security-incident-oct-21-2026
[gh-hardening]: https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions
[docker-attest]: https://docs.docker.com/build/metadata/attestations/
[slsa]: https://slsa.dev/
[temporal]: https://docs.temporal.io/
[kafka]: https://kafka.apache.org/documentation/
[pgbouncer]: https://www.pgbouncer.org/
[pg-hot-standby]: https://www.postgresql.org/docs/current/hot-standby.html
[pg-partitioning]: https://www.postgresql.org/docs/current/ddl-partitioning.html
[sre-overload]: https://sre.google/sre-book/handling-overload/
[otel-genai]: https://opentelemetry.io/docs/specs/semconv/gen-ai/
[oci-regions]: https://docs.oracle.com/iaas/Content/General/Concepts/regions.htm
[oci-genai]: https://docs.oracle.com/iaas/Content/generative-ai/regions.htm
[aws-regions]: https://aws.amazon.com/about-aws/global-infrastructure/regions_az/
[azure-az]: https://learn.microsoft.com/en-us/azure/reliability/availability-zones-region-support
