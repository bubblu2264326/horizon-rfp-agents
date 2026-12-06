/** Same-origin by default: Next.js proxies /api/* to the Python service (see next.config.ts). */
export const API = process.env.NEXT_PUBLIC_API_URL ?? "";

export type Agent = "research" | "strategy" | "qa" | "system";
export type RunStatus = "queued" | "running" | "succeeded" | "failed";

export interface RunSummary {
  slides?: number;
  qa_rounds?: number;
  gates_passed?: number;
  gates_total?: number;
  open_issues?: number;
  usd_paid?: number;
  usd_list_price?: number;
  llm_calls?: number;
  cache_hits?: number;
  wall_clock_s?: number;
  rfp_version?: string;
  /** Opening slide title: the proposal's answer in one line. */
  headline?: string;
  /** Opening slide takeaway: what we ask the client to approve. */
  ask?: string;
  revision_note?: string | null;
}

export interface Run {
  id: string;
  kind: "base" | "revised";
  mode: "live" | "replay" | "refresh";
  status: RunStatus;
  baseline: string | null;
  created: number;
  finished: number | null;
  error: string | null;
  summary: RunSummary;
}

export interface RunEvent {
  seq: number;
  ts: number;
  type: "run_start" | "run_end" | "node_start" | "node_end" | "node_error" | "log" | "llm_call";
  node: string | null;
  msg: string | null;
  /** Payload varies by event type; the stream reducer reads the fields it knows. */
  data: EventData;
}

export interface EventData {
  agent?: Agent;
  round?: number;
  duration_s?: number;
  status?: RunStatus;
  error?: string;
  verdict?: string;
  gates?: Gate[];
  issues?: Issue[];
  slides?: { id: string; title: string; takeaway?: string; chart?: string | null }[];
  governing_thought?: string;
  purpose?: string;
  model?: string;
  provider?: string;
  input_tokens?: number;
  output_tokens?: number;
  usd?: number;
  list_usd?: number;
  saved_usd?: number;
  latency_s?: number;
  cache_hit?: boolean;
  repairs?: number;
  fallback?: boolean;
  [key: string]: unknown;
}

export interface ModelRole {
  provider: string;
  model: string;
  effort: string | null;
}

export interface AppConfig {
  profile: string;
  notes: string;
  llm_mode: string;
  budget_usd: number;
  max_critique_rounds: number;
  models: Record<"research" | "strategy" | "judge" | "verifier", ModelRole>;
}

export interface Scenario {
  cost: number[];
  cost_total: number;
  npv_cash: number;
  npv_pl: number;
  runrate_y3: number;
  lever_flows: Record<string, number[]>;
}

export interface TornadoRow {
  assumption: string;
  name: string;
  npv_cash_low: number;
  npv_cash_high: number;
}

export interface BusinessCase {
  cap_usd_m: number;
  scenarios: Record<"low" | "base" | "high", Scenario>;
  tornado: TornadoRow[];
}

export interface Fact {
  display: string;
  value: unknown;
  description?: string;
}

export interface RfpKpi {
  id: string;
  name: string;
  unit: string;
  today: number;
  target: number;
  better: "higher" | "lower";
}

export interface RfpDoc {
  version: string;
  client?: string;
  context?: string;
  revision_note?: string | null;
  profile?: { sector?: string; revenue_usd_m?: number; stores?: number; distribution_centres?: number; skus?: number; suppliers?: number };
  kpis: RfpKpi[];
  requirements: { id: string; text: string; category: string }[];
  constraints?: { id: string; text: string; kind: string }[];
}

export interface Checklist {
  verdict: "PASS" | "REVISE";
  reasoning?: string;
  checks: { check: string; passed: boolean; note: string }[];
  issues: Issue[];
}

export interface CritiqueRound {
  round: number;
  partner: Checklist;
  ceo: Checklist;
}

export interface ChangeReport {
  baseline: string;
  changed: { id: string; old_title: string; new_title: string }[];
  unchanged: string[];
  added: string[];
  removed: string[];
}

export interface Gate {
  gate: string;
  name: string;
  passed: boolean;
  blocking: boolean;
  kind?: "code" | "llm";
  details: string;
  issues?: { slide_id?: string; problem?: string }[];
}

export interface Issue {
  slide_id: string;
  severity: "blocker" | "major" | "minor";
  check: string;
  problem: string;
  fix: string;
  owner: "research" | "strategy";
}

export interface SlideBlock {
  heading: string;
  bullets: string[];
}

export interface Slide {
  id: string;
  title: string;
  layout: "title" | "two_column" | "chart_left" | "table_left";
  chart: string | null;
  left: SlideBlock | null;
  right: SlideBlock;
  takeaway: string;
  evidence_ids: string[];
  assumption_flags: string[];
  requirement_ids: string[];
  must_prove: string;
  revision: number;
  facts: { key: string; display: string; provenance: string; refs: string[]; description: string }[];
  notes: string;
}

export interface RequirementDiff {
  summary: string;
  kpi_changes: { id: string; field: string; new_value: unknown }[];
  constraint_changes: { id: string | null; kind: string; text: string; params?: Record<string, unknown> }[];
  requirement_changes: { op: "add" | "remove" | "edit"; id: string; text?: string; category?: string }[];
  deck_changes: Record<string, unknown>;
  out_of_scope: string[];
}

async function j<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!r.ok) {
    const body = await r.text();
    throw new Error(`${r.status} ${r.statusText}: ${body.slice(0, 300)}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => j<{ ok: boolean; llm_mode: string; profile: string }>("/api/health"),
  config: () => j<AppConfig>("/api/config"),
  graph: () =>
    j<{ nodes: { id: string; agent: Agent }[]; edges: { source: string; target: string; conditional: boolean }[] }>(
      "/api/graph",
    ),
  rfp: () => j<RfpDoc>("/api/rfp"),
  runs: () => j<Run[]>("/api/runs"),
  run: (id: string) => j<Run>(`/api/runs/${id}`),
  start: (mode: "live" | "replay" | "refresh") => j<Run>("/api/runs", { method: "POST", body: JSON.stringify({ mode }) }),
  previewRevision: (text: string, baseline?: string | null) =>
    j<{ baseline: string | null; diff: RequirementDiff }>("/api/revisions/preview", {
      method: "POST",
      body: JSON.stringify({ text, baseline }),
    }),
  applyRevision: (diff: RequirementDiff, baseline: string | null, mode: "live" | "replay") =>
    j<Run>("/api/revisions", { method: "POST", body: JSON.stringify({ diff, baseline, mode }) }),
  file: <T,>(id: string, name: string) => j<T>(`/api/runs/${id}/files/${name}`),
  fileUrl: (id: string, name: string) => `${API}/api/runs/${id}/files/${name}`,
  eventsUrl: (id: string) => `${API}/api/runs/${id}/events`,
};
