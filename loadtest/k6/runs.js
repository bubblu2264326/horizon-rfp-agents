// Horizon API load test (k6). Every run is created in *replay* mode: the full LangGraph pipeline
// executes from recorded model responses, so a load test costs $0 and never touches a provider.
//
//   k6 run -e BASE_URL=https://api.horizon.example.com -e API_KEY=... -e PROFILE=load loadtest/k6/runs.js
//
// Profiles (PROFILE): smoke (default, CI) | load (expected peak) | stress (find the knee) | soak.
// Scenarios:
//   read    constant-arrival-rate GETs: health, config, run list  (what the console polls)
//   runs    arrival-rate run creation; each iteration then either streams the run's SSE timeline
//           to the end ("event: eof") or polls GET /api/runs/{id} until it finishes
// Targets (thresholds below) are documented in docs/ARCHITECTURE.md §7.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

const BASE_URL = (__ENV.BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
const PROFILE = __ENV.PROFILE || 'smoke';
const API_KEY = __ENV.API_KEY || '';
// The API takes the raw key in X-API-Key (mint one with `horizon apikey --tenant loadtest`).
const AUTH_HEADER = __ENV.AUTH_HEADER || 'X-API-Key';
const AUTH_SCHEME = __ENV.AUTH_SCHEME || '';
const HEALTH_PATH = __ENV.HEALTH_PATH || '/healthz';
const RUN_TIMEOUT_S = Number(__ENV.RUN_TIMEOUT_S || 120);

const DONE_OK = ['succeeded', 'awaiting_approval'];
const TERMINAL_BAD = ['failed', 'cancelled', 'rejected'];

const runCompletion = new Trend('run_completion_seconds', false);
const sseTimeToFirstEvent = new Trend('sse_time_to_first_event_ms', true);
const sseCompleted = new Rate('sse_completed');
const runsSucceeded = new Rate('runs_succeeded');
const runsCreated = new Counter('runs_created');

const PROFILES = {
  // smoke: one run every 5 s for 30 s - checks correctness, not capacity (CI).
  smoke: { readRate: 2, runUnit: '5s', runStages: [{ target: 1, duration: '30s' }], vus: 10 },
  load: {
    readRate: 50,
    runStages: [
      { target: 2, duration: '2m' },   // 2 runs/s ~ 7,200 runs/hour
      { target: 2, duration: '6m' },
      { target: 0, duration: '1m' },
    ],
    vus: 400,
  },
  stress: {
    readRate: 200,
    runStages: [
      { target: 5, duration: '3m' },
      { target: 10, duration: '3m' },
      { target: 20, duration: '3m' },
      { target: 0, duration: '1m' },
    ],
    vus: 2000,
  },
  soak: { readRate: 20, runStages: [{ target: 1, duration: '5m' }, { target: 1, duration: '2h' }], vus: 300 },
};
const P = PROFILES[PROFILE];
if (!P) throw new Error(`unknown PROFILE ${PROFILE}`);
const runDuration = P.runStages.reduce((s, x) => s + parseDuration(x.duration), 0);

export const options = {
  scenarios: {
    read: {
      executor: 'constant-arrival-rate',
      exec: 'readPath',
      rate: P.readRate,
      timeUnit: '1s',
      duration: `${runDuration}s`,
      preAllocatedVUs: Math.max(5, P.readRate),
      maxVUs: Math.max(20, P.readRate * 4),
    },
    runs: {
      executor: 'ramping-arrival-rate',
      exec: 'runLifecycle',
      startRate: 0,
      timeUnit: P.runUnit || '1s',
      stages: P.runStages,
      preAllocatedVUs: Math.ceil(P.vus / 4),
      maxVUs: P.vus,
      gracefulStop: `${RUN_TIMEOUT_S}s`,
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{kind:read}': ['p(95)<300', 'p(99)<800'],
    'http_req_duration{kind:create}': ['p(95)<500'],
    'http_req_duration{kind:status}': ['p(95)<300'],
    sse_time_to_first_event_ms: ['p(95)<1000'],
    run_completion_seconds: [PROFILE === 'smoke' ? 'p(95)<60' : 'p(95)<90'],
    runs_succeeded: ['rate>0.99'],
    sse_completed: ['rate>0.99'],
    checks: ['rate>0.99'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

function headers(extra) {
  const h = Object.assign({ 'Content-Type': 'application/json' }, extra || {});
  if (API_KEY) h[AUTH_HEADER] = `${AUTH_SCHEME}${API_KEY}`;
  return h;
}

function parseDuration(d) {
  const m = /^(\d+)(s|m|h)$/.exec(d);
  return Number(m[1]) * { s: 1, m: 60, h: 3600 }[m[2]];
}

export function setup() {
  const r = http.get(`${BASE_URL}${HEALTH_PATH}`, { headers: headers(), tags: { kind: 'read' } });
  if (r.status !== 200) throw new Error(`API not healthy at ${BASE_URL}${HEALTH_PATH}: ${r.status}`);
}

export function readPath() {
  const paths = [HEALTH_PATH, '/api/config', '/api/runs'];
  const path = paths[__ITER % paths.length];
  const r = http.get(`${BASE_URL}${path}`, { headers: headers(), tags: { kind: 'read', name: path } });
  check(r, { 'read 200': (x) => x.status === 200 });
}

export function runLifecycle() {
  const t0 = Date.now();
  const created = http.post(`${BASE_URL}/api/runs`, JSON.stringify({ mode: 'replay', require_approval: false }), {
    headers: headers(),
    tags: { kind: 'create', name: 'POST /api/runs' },
  });
  if (!check(created, { 'create 202': (x) => x.status === 202 })) return;
  runsCreated.add(1);
  const id = created.json('id');

  if (__ITER % 2 === 0) {
    streamRun(id);
  } else {
    pollRun(id);
  }
  const final = http.get(`${BASE_URL}/api/runs/${id}`, {
    headers: headers(),
    tags: { kind: 'status', name: 'GET /api/runs/{id}' },
  });
  // awaiting_approval = finished, deck held for a reviewer (if the server forces HORIZON_REQUIRE_APPROVAL).
  const ok = final.status === 200 && DONE_OK.includes(final.json('status'));
  runsSucceeded.add(ok);
  if (ok) runCompletion.add((Date.now() - t0) / 1000);
}

// SSE: k6's http client returns when the server closes the stream, which the API does after
// "event: eof". The whole timeline is in the body; time-to-first-byte approximates first event.
function streamRun(id) {
  const r = http.get(`${BASE_URL}/api/runs/${id}/events`, {
    headers: headers({ Accept: 'text/event-stream' }),
    timeout: `${RUN_TIMEOUT_S}s`,
    tags: { kind: 'sse', name: 'GET /api/runs/{id}/events' },
  });
  sseTimeToFirstEvent.add(r.timings.waiting);
  const done = r.status === 200 && typeof r.body === 'string' && r.body.includes('event: eof');
  sseCompleted.add(done);
  check(r, {
    'sse 200': (x) => x.status === 200,
    'sse has events': (x) => typeof x.body === 'string' && x.body.includes('\nid: '),
    'sse reached eof': () => done,
  });
}

function pollRun(id) {
  const deadline = Date.now() + RUN_TIMEOUT_S * 1000;
  while (Date.now() < deadline) {
    const r = http.get(`${BASE_URL}/api/runs/${id}`, {
      headers: headers(),
      tags: { kind: 'status', name: 'GET /api/runs/{id}' },
    });
    check(r, { 'status 200': (x) => x.status === 200 });
    const s = r.status === 200 ? r.json('status') : null;
    if (DONE_OK.includes(s) || TERMINAL_BAD.includes(s)) return;
    sleep(1);
  }
}
