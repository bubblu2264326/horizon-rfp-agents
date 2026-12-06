# Production runtime

How runs are stored, queued, executed, resumed, streamed and observed. Code: `src/horizon_rfp_agents/runtime/`.

Everything defaults to a **zero-dependency dev mode** (files on disk, runs executed inside the API
process). Each production backend is switched on by an environment variable, with no code changes.

| Concern | Dev default (nothing set) | Production |
|---|---|---|
| Run records, event log, artefact index | `runs/<id>/` files (`FileRunStore`) | Postgres (`DATABASE_URL`) |
| Job queue | in-process thread pool (`InlineQueue`) | Postgres table, `SELECT … FOR UPDATE SKIP LOCKED` (`SqlQueue`) |
| Who executes runs | the API process | `horizon worker` processes |
| Resume after a crash | LangGraph SQLite checkpointer (`runs/.checkpoints.sqlite`) | LangGraph Postgres checkpointer |
| Live events across replicas | in-process condition variable | Redis Streams (`REDIS_URL`); without Redis, DB polling |
| Artefacts (pptx, html, json) | `runs/<id>/<name>` | S3 / MinIO (`OBJECT_STORE=s3`) |
| Auth | open, single `default` tenant | `X-API-Key`, hashed keys per tenant (`HORIZON_API_KEYS`) |

`DATABASE_URL=sqlite:///path/horizon.db` gives the production code path (SQL store, DB queue, separate
workers) on a single host with no services; it is what most tests use.

## Contract

### Commands

| Command | What it does |
|---|---|
| `horizon api [--host 0.0.0.0] [--port 8000] [--graceful-timeout 30]` | Production API (FastAPI under uvicorn, JSON logs honoured). |
| `horizon worker [--concurrency N] [--metrics-port 9100]` | Queue consumer. Needs `DATABASE_URL`. Serves `/healthz` and `/metrics` on 9100. |
| `horizon migrate [--revision head]` | Applies Alembic migrations and creates the LangGraph checkpoint tables. Needs `DATABASE_URL`. |
| `horizon apikey [--tenant T]` | Mints a key and prints its `HORIZON_API_KEYS` entry (the key is shown once). |
| `horizon serve`, `horizon run`, `horizon replay`, `horizon revise` | Unchanged. `serve` = the same app on 127.0.0.1; `run`/`replay`/`revise` execute synchronously in the CLI as before. |

### Environment

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | unset → filesystem | `postgresql://…` (psycopg 3 driver is pinned automatically) or `sqlite:///…` |
| `REDIS_URL` | unset → in-process / DB polling | Redis for event fan-out |
| `OBJECT_STORE` | `local` | `local` or `s3` |
| `S3_ENDPOINT_URL` | unset (AWS) | e.g. `http://minio:9000` |
| `S3_BUCKET` | — | required for `s3` |
| `S3_PREFIX` | `runs/` | key prefix inside the bucket |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` | — | standard AWS chain (instance roles work too) |
| `HORIZON_WORKER_CONCURRENCY` | `2` | parallel runs per worker process (and inline pool size) |
| `HORIZON_API_KEYS` | unset → auth off | comma-separated `<tenant>:<sha256-hex>`; a bare hash means tenant `default` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset → no exporter | enables OTLP/HTTP span export (other `OTEL_*` vars apply) |
| `LOG_FORMAT` | `text` | `json` for one JSON object per line |
| `LOG_LEVEL` | `INFO` | |
| `HORIZON_QUEUE` | `db` if `DATABASE_URL` else `inline` | force `inline` (e.g. one-box deploy on Postgres without workers) |
| `HORIZON_RUNS_DIR` | `<repo>/runs` | local run/artefact root |
| `HORIZON_JOB_LEASE_S` | `60` | visibility timeout; heartbeat every lease/3 |
| `HORIZON_JOB_MAX_ATTEMPTS` | `3` | then the run fails (dead-letter) |
| `HORIZON_JOB_BACKOFF_S` / `_MAX_S` | `5` / `300` | retry backoff base / cap |
| `HORIZON_WORKER_POLL_S` | `1.0` | idle poll interval |
| `HORIZON_WORKER_DRAIN_S` | `120` | SIGTERM drain budget |
| `HORIZON_WORKER_METRICS_PORT` | `9100` | worker `/healthz` + `/metrics` |
| `HORIZON_CHECKPOINTS` | `1` | `0` disables resume checkpoints |
| `HORIZON_AUTO_MIGRATE` | `1` for SQLite, `0` for Postgres | migrate on startup |
| `HORIZON_TENANT_MAX_CONCURRENT_RUNS` | `4` | queued + running runs per tenant |
| `HORIZON_TENANT_DAILY_BUDGET_USD` | `25` | per tenant per UTC day |
| `HORIZON_EVENT_POLL_S` | `0.5` | SSE poll interval when there is no Redis |

The web console needs one extra variable when keys are on: `HORIZON_API_KEY` in the Next.js server
environment. `web/src/proxy.ts` adds it as `X-API-Key` to proxied `/api/*` requests, server-side only.

### Ports and endpoints

API on **8000**:

| Endpoint | Notes |
|---|---|
| `GET /healthz` | Liveness. Never touches dependencies. Open. |
| `GET /readyz` | Readiness: DB reachable **and schema at Alembic head**, queue, object store, Redis. 200 / 503 with per-check detail. Open. |
| `GET /metrics` | Prometheus text format. Open (restrict at the network layer). |
| `GET /api/health`, `/api/config`, `/api/graph`, `/api/rfp` | Unchanged (`/api/health` adds `backends`). |
| `GET /api/runs`, `POST /api/runs`, `GET /api/runs/{id}` | Unchanged shapes, scoped to the caller's tenant; run JSON adds `tenant_id`, `started`, `attempt`. `POST` may answer **429** `{"detail": {"reason": "concurrency" or "budget", "detail": "..."}}`. |
| `POST /api/runs/{id}/cancel` | New. 202 with the run; queued runs are cancelled at once, running ones at the next graph node. |
| `GET /api/runs/{id}/events` | SSE, unchanged wire format (`id: <seq>`, `event: <type>`, `data: <json>`, final `event: eof`); resumes with `Last-Event-ID`; served by any replica. |
| `GET /api/runs/{id}/files/{name}` | Unchanged allow-list; streams from S3 when artefacts live there. |
| `POST /api/revisions/preview`, `POST /api/revisions` | Unchanged. |

Worker on **9100**: `GET /healthz` (503 once the loop stalls or is draining) and `GET /metrics`.

New run statuses and event types the console may see: status `cancelled`; events `run_resumed`
(a worker picked the run up again, `data.after_node` = last completed node) and `run_retry` (an attempt
failed and the run is queued again). `run_end` is still emitted exactly once, at the terminal state.

## Architecture

```
            ┌────────────┐  INSERT run + job (one txn)   ┌─────────────────────────────┐
 browser ──►│ API replica│──────────────────────────────►│ Postgres                    │
  (SSE)  ◄──│  (N of)    │◄── read events after seq ──── │ runs · run_events · jobs ·  │
            └─────▲──────┘                               │ artifacts · checkpoints     │
                  │ XREAD BLOCK (wake-up)                └──────▲──────────────▲───────┘
            ┌─────┴──────┐  XADD 0-<seq+1>   ┌───────────────┐  │ claim/lease  │ checkpoint
            │   Redis    │◄──────────────────│ horizon worker│──┘ heartbeat    │ per node
            └────────────┘                   │  (M of)       │─────────────────┘
                                             └──────┬────────┘
                                                    │ deck.pptx, trace.html, *.json
                                                    ▼
                                               S3 / MinIO
```

### Storage (`store.py`, `db.py`, `migrations/`)

Tables (Alembic revision `0001_initial`):

* `runs`: id, tenant_id, kind, mode, status, baseline, created/started/finished/updated, attempt,
  error, summary (JSONB), inputs (JSONB: the RFP the run executes, so workers need nothing else).
* `run_events`: primary key (run_id, seq). The worker allocates seq; a second writer for the same
  seq gets a unique violation, which fences off a zombie worker (see below).
* `artifacts`: (run_id, name) → object key, size, sha256, content type.
* `jobs`: the queue (below). A unique constraint on `run_id` makes enqueue idempotent.

Run creation, the admission check and the job row are written in **one transaction** (on Postgres
under a per-tenant `pg_advisory_xact_lock`), so a run can never exist without its job or pass the
limits concurrently.

`FileRunStore` keeps the original `runs/<id>/status.json` + `events.jsonl` layout (plus `inputs.json`)
and still reads runs created before this runtime existed. It is single-host only.

Artefacts are written by the pipeline into a working folder (the run folder itself in local mode, a
temp dir otherwise) and then uploaded with metadata recorded. The local object store maps
`<run_id>/<name>` to `runs/<run_id>/<name>`, so dev mode is byte-for-byte the old layout.

### Queue and workers (`queue.py`, `worker.py`)

**Choice: a Postgres queue (`SELECT … FOR UPDATE SKIP LOCKED` + leases), not Celery/arq/Dramatiq.**
Reasons: runs already live in Postgres, so enqueue is transactional with the run row (no "run without
job" or "job without run" states); one fewer stateful service (Redis stays optional and only carries
ephemeral wake-ups); our load is a few long jobs (minutes each), far below where Postgres queues need
tuning; and every requirement (leases, heartbeat, fencing, cancellation, backoff) is a few explicit SQL
statements we can test, rather than broker semantics (Celery's Redis `visibility_timeout` redelivers
long tasks unless tuned, and `acks_late` is needed for at-least-once). This is the design of mature
libraries such as Oban, good_job, River, procrastinate and pgqueuer. Sources: PostgreSQL docs on
[`FOR UPDATE SKIP LOCKED`](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE);
pgqueuer's [skip-locked reference](https://janbjorge.github.io/pgqueuer/reference/skip-locked/) (row locks
do not survive a crash, so a heartbeat timeout must reclaim stale rows);
[brandur.org/postgres-queues](https://www.brandur.org/postgres-queues) and PlanetScale's
[keeping a Postgres queue healthy](https://www.planetscale.com/blog/keeping-a-postgres-queue-healthy)
(keep transactions short, partial index on ready rows, watch dead tuples); Microsoft's
[consequences of using Postgres as a job queue](https://techcommunity.microsoft.com/blog/adforpostgresql/potential-consequences-of-using-postgres-as-a-job-queue/4514332)
for the limits. If volume ever needs it, the `JobQueue` interface is small enough to swap for a broker.

Semantics:

* **Claim**: in one short transaction, pick the oldest ready job (`queued` and `run_after <= now`, or
  `running` with an expired lease) with `FOR UPDATE SKIP LOCKED`, then a guarded `UPDATE` sets
  `status=running`, `attempts+1`, `worker_id`, `lease_until = now + HORIZON_JOB_LEASE_S`. On SQLite the
  write lock taken at `BEGIN IMMEDIATE` gives the same exclusivity
  ([SQLAlchemy pysqlite recipe](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#serializable-isolation-savepoints-transactional-ddl)).
  A partial index on `status IN ('queued','running')` keeps the scan proportional to the backlog.
* **Lease + heartbeat**: a thread per job renews the lease every lease/3. A crashed worker stops renewing;
  after the lease expires another worker claims the job (visibility timeout) and the run resumes.
* **Fencing**: heartbeats and acks are conditioned on `(worker_id, attempts)`. A worker that was paused
  past its lease learns on its next heartbeat that it lost the job and stops at the next node; its event
  writes would also collide on `(run_id, seq)`. It never overwrites the new owner's results.
* **Retries**: ordinary exceptions re-queue the job with exponential backoff and equal jitter
  ([AWS Architecture Blog](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)),
  up to `HORIZON_JOB_MAX_ATTEMPTS`. Deterministic failures do not retry: replay-cache miss, budget
  exceeded, invalid input, cancellation. A lease that expires on the final attempt dead-letters the job
  and fails the run with a `run_end` event.
* **Cancellation**: `POST /api/runs/{id}/cancel`. Queued: cancelled in the same transaction. Running:
  `cancel_requested` is set; the worker sees it on the next heartbeat and the run stops at the next graph
  node boundary (`run_end` with `status=cancelled`).
* **Delivery is at-least-once; execution is idempotent**: a job whose run is already terminal is acked
  without running; a re-delivered run resumes from its checkpoint instead of starting over.
* **Graceful shutdown**: SIGTERM/SIGINT stop claiming; in-flight runs get `HORIZON_WORKER_DRAIN_S` to
  finish. Anything still running is handed back (`status=queued`, attempt not counted) and resumes on
  another worker. Set the orchestrator's grace period (Kubernetes `terminationGracePeriodSeconds`) a bit
  above the drain budget.
* **Concurrency**: `--concurrency` / `HORIZON_WORKER_CONCURRENCY` runs per process; scale out with more
  processes. The LLM layer's own `max_parallel` still bounds calls within a run.

`InlineQueue` (dev) runs the same executor on a thread pool inside the API with the same retries and
cancellation. On API startup it re-enqueues runs left `queued`/`running`, which then resume from their
checkpoints.

### Resumable runs (`executor.py`)

**Choice: LangGraph's own checkpointer** (`langgraph-checkpoint-postgres`, SQLite saver in dev) rather than
a hand-rolled step table. The graph is compiled with `Pipeline.build(checkpointer=...)` (the only change
to `graph.py`), invoked with `thread_id = run_id` and `durability="sync"` so a node's output is durable
before the next node starts. On re-delivery the executor inspects `get_state()`: pending nodes →
`invoke(None, config)` continues after the last completed node (LangGraph
[durable execution](https://docs.langchain.com/oss/python/langgraph/durable-execution)); a finished graph
whose outputs were lost → outputs are written from the saved state; nothing saved → a fresh start. A step
table would have meant serialising the same state ourselves and re-implementing routing on resume.
Re-executed model calls inside the interrupted node are served by the existing record/replay cache, so
resuming costs nothing extra. Checkpoints are deleted when the run's outputs are safely stored.

Two details: the pipeline state contains the business-case engine (a plain object), so the serializer is
LangGraph's `JsonPlusSerializer` with `pickle_fallback=True` and an explicit msgpack allow-list of this
package's Pydantic/enum/dataclass types (the checkpoint tables are written only by our workers, the same
trust boundary as the runs table). And the cost ledger lives in memory, so on resume it is rebuilt from
the run's earlier `llm_call` events; `cost.json` and the manifest cover all attempts.

Tests kill a worker process with `os._exit(137)` inside the QA node and check that a second worker
resumes at QA, that no earlier node runs twice, that the event sequence has no gaps across both
processes, and that the cost ledger covers both attempts (SQLite and Postgres checkpointers).

### Events across replicas (`eventstream.py`)

The worker's `PersistentEventBus` (a drop-in for the pipeline's `EventBus`) writes each event to
`run_events` **first**; the store is the source of truth. It then publishes a wake-up:

* **Redis Streams** (`REDIS_URL`): stream `horizon:run:<id>:events`, entry id `0-<seq+1>`, capped and
  expiring after 24 h. A follower does `XREAD BLOCK` from `0-<last seq + 1>`, so it wakes exactly when
  something newer exists ([Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/)).
* **No Redis, DB queue**: followers poll `run_events` every `HORIZON_EVENT_POLL_S`.
* **Inline**: a condition variable.

`GET /api/runs/{id}/events` on any replica reads stored events after `Last-Event-ID`
([SSE spec](https://html.spec.whatwg.org/multipage/server-sent-events.html#the-last-event-id-header)), then
waits on the fan-out and re-reads the store. A lost or trimmed Redis message only delays delivery; it
cannot drop or reorder events. The stream ends at `run_end` (or when the run is terminal), followed by
`event: eof`. Keep-alive comments go out every 10 s. Redis pub/sub was rejected because it drops messages
for disconnected subscribers; Postgres `LISTEN/NOTIFY` would also work and is a natural option if Redis
is unwanted.

### Tenancy, auth and limits (`auth.py`, `store.check_limits`)

* `tenant_id` is on every run and every query; a run from another tenant is a 404. Without
  `HORIZON_API_KEYS` everything is tenant `default`.
* `X-API-Key` is hashed (SHA-256) and compared in constant time against the configured hashes; only
  hashes are configured (`horizon apikey` prints a key and its entry). `/healthz`, `/readyz`, `/metrics`,
  `/api/health` stay open for probes. The middleware is pure ASGI, so SSE is not buffered.
* The web console keeps its basic-auth proxy; it forwards `HORIZON_API_KEY` server-side.
* Admission before enqueue, atomic with run creation: at most `HORIZON_TENANT_MAX_CONCURRENT_RUNS`
  queued+running runs, and a **daily budget**: spend of today's finished runs plus a worst-case
  reservation (`SETTINGS.run_budget_usd`, the per-run hard cap) for each active run, plus the new run's
  reservation, must stay within `HORIZON_TENANT_DAILY_BUDGET_USD`. Replay runs cost nothing and skip the
  budget check. Violations return 429.

### Observability (`metrics.py`, `tracing.py`, `logs.py`)

Prometheus metrics (API and worker):

| Metric | Type | Labels |
|---|---|---|
| `horizon_runs` | gauge (scrape-time, from the DB) | status |
| `horizon_queue_depth` | gauge (scrape-time) | state = queued / running |
| `horizon_run_duration_seconds` | histogram | status |
| `horizon_runs_finished_total`, `horizon_run_retries_total` | counter | status |
| `horizon_llm_calls_total` | counter | provider, model, agent, cache_hit, ok |
| `horizon_llm_tokens_total` | counter | provider, model, direction |
| `horizon_llm_cost_usd_total`, `horizon_llm_list_cost_usd_total` | counter | provider, model(, agent) |
| `horizon_gate_results_total` | counter | gate, result = passed / failed |
| `horizon_graph_node_duration_seconds` | histogram | node |

Gate pass rate: `sum(rate(horizon_gate_results_total{result="passed"}[1h])) / sum(rate(horizon_gate_results_total[1h]))`.
Counters are emitted by the process that executes runs (scrape workers on :9100); the gauges come from
the database, so every replica reports the same values.

Tracing: one `horizon.run` span per attempt, a `graph.node <name>` child per node execution, and a
`chat <model>` grandchild per model call following the
[OTel GenAI span conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/)
(`gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` /
`output_tokens`, `gen_ai.agent.name`, plus `horizon.cost_usd`, `horizon.cache_hit`). Spans are derived
from the event stream, so agents and the LLM layer need no tracing code. The exporter (OTLP/HTTP) is
installed only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; otherwise the no-op tracer costs nothing. The
GenAI conventions are still "Development" status, so attribute names may change.

Logging: `LOG_FORMAT=json` emits `ts, level, logger, msg, run_id, tenant_id, trace_id, span_id` plus any
`extra` fields; `run_id`/`tenant_id` come from context variables set around every run execution.

## Running it

```bash
# dev, as before: nothing to install
uv run horizon serve

# single host, production code path, no services
export DATABASE_URL=sqlite:///$PWD/runs/horizon.db
uv run horizon api --host 127.0.0.1 &
uv run horizon worker --concurrency 2

# production
export DATABASE_URL=postgresql://horizon:***@db:5432/horizon REDIS_URL=redis://redis:6379/0
export OBJECT_STORE=s3 S3_BUCKET=horizon-runs S3_ENDPOINT_URL=http://minio:9000 LOG_FORMAT=json
uv run horizon migrate                       # once per release, before rolling out
uv run horizon api                           # N replicas behind a load balancer (readiness: /readyz)
uv run horizon worker --concurrency 4        # M replicas (liveness: :9100/healthz)
```

Load balancers in front of the API must not buffer `text/event-stream` (the API already sends
`X-Accel-Buffering: no` and `Cache-Control: no-cache`).

## Tests

```bash
uv run pytest                       # everything, offline (replay cache, fakeredis, moto, embedded Postgres)
uv run pytest -m "not slow"         # skip full pipeline runs
uv run pytest -m postgres           # only the Postgres suite (skips if pgserver cannot start)
```

| File | Covers |
|---|---|
| `tests/test_runtime_units.py` | settings; both run stores (round trip, tenant scoping, ordered events, legacy runs, limits); migrations; local + S3 (moto) object stores; queue claim/lease/expiry/fencing/retry/dead-letter/release/cancel; idempotent ack; event bus resume; live follow; Redis Streams fan-out across two runtimes; API keys; metrics; GenAI spans; JSON logs |
| `tests/test_runtime_api.py` | `/healthz`, `/readyz` (incl. failure), `/metrics`; backward-compatible run JSON; 401s and tenant isolation; 429 concurrency/budget; cancel endpoint + SSE end; revision submission |
| `tests/test_runtime_runs.py` (slow) | full inline run through the API (SSE, files, metrics); worker + S3 + Redis production shape; **worker killed mid-pipeline then resumed**; retry resumes instead of restarting; non-retryable failure; cancel (inline and via worker heartbeat); graceful drain hands the run back and the zombie stays fenced |
| `tests/test_runtime_postgres.py` | migrations, JSONB, event fencing, SKIP LOCKED under 6 concurrent claimers, atomic per-tenant admission, kill-and-resume with the Postgres checkpointer |

Not covered by automated tests: a real Redis server and real S3/MinIO (fakeredis and moto stand in), the
OTLP exporter against a collector, multi-host clock skew, and load/soak behaviour.

## Known limits and next steps

* Lease expiry uses each worker's wall clock (`time.time()` stored in the row); keep hosts NTP-synced, or
  move lease arithmetic to the database clock (`now()`) if hosts drift.
* Cancellation and lease loss take effect at node boundaries; a long node (e.g. a full slide rewrite)
  finishes its in-flight model calls first.
* The filesystem store is single-host; use SQLite or Postgres for multiple processes.
* Retention: `run_events`, finished `jobs` and S3 objects grow without bound; add a TTL job when needed.
* Metrics counters live in the executing process; with the inline queue the API reports them.
* Runs created by the CLI (`horizon run`) bypass the runtime and appear only in filesystem mode.
