/** Same-origin by default: Next.js proxies /api/* to the Python service (see next.config.ts). */
export const API = process.env.NEXT_PUBLIC_API_URL ?? "";

export type Agent = "research" | "strategy" | "qa" | "system";
export type RunStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "awaiting_approval"
  | "rejected";

export type Residency = "global" | "gcc" | "gcc-sa" | (string & {});

export interface RunSummary {
  /** The client the proposal is for, from the run's own brief. */
  client?: string;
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
  /** Written when the compliance report is: residency profile, review state, refused model calls. */
  compliance?: { residency?: Residency; human_review?: string; policy_refusals?: number };
  human_review?: string;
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
  attempt?: number;
  started?: number;
}

export interface RunEvent {
  seq: number;
  ts: number;
  type:
    | "run_start"
    | "run_end"
    | "node_start"
    | "node_end"
    | "node_error"
    | "log"
    | "llm_call"
    | "run_resumed"
    | "run_retry"
    | "compliance";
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
  /** run_resumed / run_retry */
  attempt?: number;
  after_node?: string | null;
  /** compliance */
  residency?: Residency;
  human_review?: string;
  policy_refusals?: number;
  [key: string]: unknown;
}

export interface ModelRole {
  provider: string;
  model: string;
  effort: string | null;
}

/** One entry of the gate catalogue (`gates.GATE_CATALOGUE`). */
export interface GateInfo {
  gate: string;
  kind: "code" | "llm" | "code+llm" | (string & {});
  blocking: boolean;
  checks: string;
}

export interface ResidencyInfo {
  profile: Residency;
  description?: string;
  home_region?: string | null;
  allowed_regions?: string[];
}

export interface AppConfig {
  profile: string;
  notes: string;
  llm_mode: string;
  budget_usd: number;
  max_critique_rounds: number;
  models: Record<"research" | "strategy" | "judge" | "verifier", ModelRole>;
  gates?: GateInfo[];
  judge_panel?: ModelRole[];
  support_verifiers?: ModelRole[];
  /** Default residency for runs started without a tenant (absent on older API builds). */
  residency?: ResidencyInfo;
}

export interface Health {
  ok: boolean;
  llm_mode: string;
  profile: string;
  backends?: { store?: string; queue?: string; object_store?: string; events?: string };
}

/* ------------------------------------------------------------------ release gate and compliance */

export interface Approval {
  required: boolean;
  status: "awaiting_approval" | "approved" | "rejected" | "not_required";
  requested_utc?: string;
  reviewer?: string;
  decided_utc?: string;
  note?: string;
}

export interface ComplianceModel {
  endpoint: string;
  operator: string | null;
  provider: string | null;
  model: string;
  region: string | null;
  in_gcc: boolean;
  cross_border: boolean | null;
  training_on_data: string | null;
  roles: string[];
  agents: string[];
  data_classes: string[];
  calls: number;
  live_calls: number;
  cache_hits: number;
  failed_calls: number;
}

export interface FrameworkRow {
  framework: string;
  requirement: string;
  status: "met" | "pending" | "partial" | "client" | (string & {});
  evidence: string;
}

/** `compliance.json`, schema horizon.compliance/v1 (src/horizon_rfp_agents/compliance/register.py). */
export interface ComplianceReport {
  schema: string;
  run_id: string;
  generated_utc: string;
  run_status: string | null;
  tenant: string | null;
  actor: string;
  residency: {
    profile: Residency;
    description: string;
    home_region: string | null;
    allowed_regions: string[];
    personal_data_regions: string[];
    training_providers_tolerated_up_to: string | null;
  };
  data: {
    inputs: Record<string, string>;
    classes_processed: Record<string, number>;
    highest_class: string;
    personal_data_sent_to_models: boolean;
  };
  models: ComplianceModel[];
  redaction: {
    enabled: boolean;
    engine: string;
    totals: Record<string, number>;
    calls_with_redactions: number;
    limitations: string;
  };
  policy: {
    decisions: Record<string, number>;
    refusals: { agent: string; purpose: string; reason: string }[];
    violations: number;
  };
  human_review: Approval;
  audit: { file: string; records: number; head: string; keyed: boolean; verify: string };
  findings: { severity: "info" | "warning" | (string & {}); code: string; message: string }[];
  frameworks: FrameworkRow[];
  slide: {
    processing_regions: string[];
    all_processing_in_gcc: boolean;
    redactions_total: number;
    policy_refusals: number;
    human_review?: string;
    reviewer?: string | null;
  };
}

export interface AuditVerify {
  ok: boolean;
  records: number;
  head: string;
  errors: string[];
}

/* ------------------------------------------------------------------ quality layer (quality.json) */

/** Deck score per QA round: [blocking fails, serious issues, failed gates, critic findings]; lower is better. */
export type RoundScore = [number, number, number, number];

export interface StorylineCandidate {
  mandate: string;
  /** [serious failed items, all failed items] */
  score: [number, number];
  failed: Record<string, string[]>;
  slides: number;
  chosen: boolean;
}

export interface Tiebreak {
  between: [string, string];
  winner: "A" | "B" | "tie" | (string & {});
  consistent: number;
  inconsistent: number;
  votes: { judge: string; ab: string; ba: string; consistent: boolean }[];
}

export interface DebateArgument {
  stance: "bull" | "bear" | (string & {});
  summary: string;
  points: { slide_id: string; point: string; severity: string }[];
}

export interface SupportVote {
  verifier: string;
  claim_id: string;
  verdict: "supported" | "partial" | "unsupported" | "not_factual" | (string & {});
  reason?: string;
  quote?: string;
}

export interface SupportRound {
  round: number;
  votes: Record<string, SupportVote[]>;
  removed: { slide_id: string; where: string; action: string }[];
  details: string;
}

export interface CriticRound {
  round: number;
  critic: string;
  failed: string[];
  llm: {
    reasoning?: string;
    items: { id: string; passed: boolean; slide_ids: string[]; quote: string; note: string }[];
    checks: { check: string; passed: boolean; note: string }[];
    issues: Issue[];
    verdict: string;
  } | null;
}

export interface Lever {
  id: string;
  name: string;
  category: string;
  pillar?: string;
  time_to_value?: string;
}

export interface Locks {
  levers: Lever[];
  headline_template?: string;
  governing_thought: string;
  verdicts: Record<string, string>;
  source?: string;
}

export interface QualityReport {
  stop_reason: "clean" | "plateau" | "cap" | (string & {});
  score_history: RoundScore[];
  kept_round: number;
  judge_panel: string[];
  support_verifiers: string[];
  settings: Record<string, number | boolean>;
  headline?: { template: string; text: string; polished: boolean; reason: string } | null;
  governing_thought: string;
  verdicts: Record<string, string>;
  locks: Locks | null;
  ghost_candidates: (StorylineCandidate | { tiebreak: Tiebreak })[];
  debates: { round: number; arguments: DebateArgument[] }[];
  support: SupportRound[];
  method_critics: CriticRound[];
}

/** deck_qa.json: visual QA of the rendered deck (bounds, overflow, contrast, density, parity). */
export interface DeckQa {
  passed: boolean;
  errors: number;
  warnings: number;
  issues: { slide: string; severity: "error" | "warning" | (string & {}); check: string; element?: string; detail?: string }[];
}

export interface Stability {
  runs: number;
  score: number;
  components: Record<string, number>;
  secondary?: Record<string, number>;
  compared_runs?: string[];
}

export interface Manifest {
  run_id: string;
  qa_rounds: number;
  kept_round: number;
  unresolved_issues: number;
  final_gates: Record<string, boolean>;
  quality?: Pick<QualityReport, "stop_reason" | "score_history" | "judge_panel" | "support_verifiers" | "settings" | "headline">;
  stability?: Stability;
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
  /** Regional variant, e.g. "GCC" (data/rfp/horizon_gcc.yaml); null for the original brief. */
  region?: string | null;
  context?: string;
  revision_note?: string | null;
  profile?: { sector?: string; markets?: string[]; revenue_usd_m?: number; stores?: number; distribution_centres?: number; skus?: number; suppliers?: number };
  kpis: RfpKpi[];
  requirements: { id: string; text: string; category: string }[];
  constraints?: { id: string; text: string; kind: string }[];
}

/** intake.BriefDraft: what a client's brief states; null where it is silent. */
export interface DraftKpi {
  canonical: "K-REV" | "K-GM" | "K-WASTE" | "K-LOST" | "K-INV" | "K-FA" | "K-OSA" | "K-OTD" | "other";
  name: string;
  unit: string;
  today: number | null;
  target: number | null;
  better: "higher" | "lower" | null;
}

export interface BriefDraft {
  client: string | null;
  sector: string | null;
  region: string | null;
  markets: string[];
  currency: string | null;
  revenue_usd_m: number | null;
  stores: number | null;
  distribution_centres: number | null;
  skus: number | null;
  suppliers: number | null;
  context: string;
  kpis: DraftKpi[];
  scope: string[];
  outputs: string[];
  budget_cap_usd_m: number | null;
  horizon_years: number | null;
  time_to_value_months: number | null;
  exclusions: string[];
  other_constraints: string[];
  min_slides: number | null;
  max_slides: number | null;
  missing: string[];
}

export interface IntakeCheck {
  ready: boolean;
  blocking: string[];
  warnings: string[];
  missing: string[];
  coverage: { level: "strong" | "partial" | "weak"; note: string };
}

export interface IntakeResult {
  draft: BriefDraft;
  rfp: RfpDoc | null;
  check: IntakeCheck;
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

/** An HTTP error from the API. `detail` is FastAPI's human-readable message when there is one. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(`${status}: ${detail}`);
  }
}

async function j<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!r.ok) {
    const body = await r.text();
    let detail = body.slice(0, 300) || r.statusText;
    try {
      const d = (JSON.parse(body) as { detail?: unknown }).detail;
      if (typeof d === "string") detail = d;
      else if (Array.isArray(d)) detail = d.map((x: { msg?: string }) => x.msg ?? "").filter(Boolean).join("; ") || detail;
      else if (d && typeof d === "object") detail = JSON.stringify(d);
    } catch {
      /* not JSON: keep the text */
    }
    throw new ApiError(r.status, detail);
  }
  return r.json() as Promise<T>;
}

type StartMode = "live" | "replay" | "refresh";

export const api = {
  health: () => j<Health>("/api/health"),
  config: () => j<AppConfig>("/api/config"),
  graph: () =>
    j<{ nodes: { id: string; agent: Agent }[]; edges: { source: string; target: string; conditional: boolean }[] }>(
      "/api/graph",
    ),
  rfp: () => j<RfpDoc>("/api/rfp"),
  runs: () => j<Run[]>("/api/runs"),
  run: (id: string) => j<Run>(`/api/runs/${id}`),
  /** `requireApproval` null leaves the server default (HORIZON_REQUIRE_APPROVAL). */
  /** `rfp` from /api/intake runs a client's own brief; omitted, the shipped sample brief is used. */
  start: (mode: StartMode, requireApproval: boolean | null = null, rfp: RfpDoc | null = null) =>
    j<Run>("/api/runs", {
      method: "POST",
      body: JSON.stringify(rfp ? { mode, require_approval: requireApproval, rfp } : { mode, require_approval: requireApproval }),
    }),
  /** Read a pasted or uploaded brief into a draft (one model call). Gaps come back in `check`, never filled in. */
  intake: (body: { text?: string; file_name?: string; file_b64?: string }) =>
    j<IntakeResult>("/api/intake", { method: "POST", body: JSON.stringify(body) }),
  /** Re-check an edited draft (no model call): the RFP once nothing blocking remains. */
  intakeCheck: (draft: BriefDraft) =>
    j<Omit<IntakeResult, "draft">>("/api/intake/check", { method: "POST", body: JSON.stringify({ draft }) }),
  cancel: (id: string) => j<Run>(`/api/runs/${id}/cancel`, { method: "POST" }),
  approve: (id: string, reviewer: string, note = "") =>
    j<{ run: Run; approval: Approval }>(`/api/runs/${id}/approve`, { method: "POST", body: JSON.stringify({ reviewer, note }) }),
  reject: (id: string, reviewer: string, note = "") =>
    j<{ run: Run; approval: Approval }>(`/api/runs/${id}/reject`, { method: "POST", body: JSON.stringify({ reviewer, note }) }),
  compliance: (id: string) => j<ComplianceReport>(`/api/runs/${id}/compliance`),
  verifyAudit: (id: string) => j<AuditVerify>(`/api/runs/${id}/audit/verify`),
  previewRevision: (text: string, baseline?: string | null) =>
    j<{ baseline: string | null; diff: RequirementDiff }>("/api/revisions/preview", {
      method: "POST",
      body: JSON.stringify({ text, baseline }),
    }),
  applyRevision: (diff: RequirementDiff, baseline: string | null, mode: "live" | "replay") =>
    j<Run>("/api/revisions", { method: "POST", body: JSON.stringify({ diff, baseline, mode }) }),
  file: <T,>(id: string, name: string) => j<T>(`/api/runs/${id}/files/${name}`),
  fileUrl: (id: string, name: string) => `${API}/api/runs/${id}/files/${name}`,
  /** HTTP status of an artefact without downloading it: 200, 404 (not produced) or 409 (withheld). */
  probe: async (id: string, name: string) => {
    const ctrl = new AbortController();
    try {
      const r = await fetch(`${API}/api/runs/${id}/files/${name}`, { cache: "no-store", signal: ctrl.signal });
      return r.status;
    } catch {
      return 0;
    } finally {
      ctrl.abort(); // headers are enough; don't pull the whole file
    }
  },
  eventsUrl: (id: string) => `${API}/api/runs/${id}/events`,
};

/* ------------------------------------------------------------------ knowledge layer (/api/kb, knowledge/api.py) */

export interface KbHit {
  chunk_id: string;
  doc_id: string;
  text: string;
  /** Offsets of `text` within its document; quote_spans use the same frame. */
  start: number;
  end: number;
  section: string;
  collection: string;
  meta: {
    title: string;
    publisher?: string;
    year?: number | null;
    geography?: string;
    source_type?: string;
    reliability?: "A" | "B" | "C" | "D" | (string & {});
    url?: string;
    topics?: string[];
    evidence_ids?: string[];
  };
  score: number;
  quote_spans: { evidence_id: string; start: number; end: number }[];
  citation: string;
}

export interface KbSearchParams {
  q: string;
  k?: number;
  geography?: string;
  min_reliability?: string;
  source_type?: string;
  topic?: string;
  year_min?: number;
  year_max?: number;
}

export interface KgNode {
  id: string;
  type: string;
  label: string;
  props: Record<string, unknown>;
}

export interface KgEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  props: Record<string, unknown>;
}

export interface KnowledgeGraph {
  nodes: KgNode[];
  edges: KgEdge[];
  node_types: Record<string, string>;
  edge_types: Record<string, string>;
  stats: { nodes: number; edges: number; node_types: Record<string, number>; edge_types: Record<string, number> };
}

export interface KgImpact {
  node: KgNode;
  affected_count: number;
  by_type: Record<string, string[]>;
  slides_to_revise: string[];
}

export interface KgEvidence {
  node: string;
  evidence: (KgNode & { depth: number; via: string[] })[];
}

export interface KbRule {
  id: string;
  rule: string;
  check: "code" | "llm" | "human";
  applies_to: string;
  verified: boolean;
  evidence_ids: string[];
  method_id: string;
}

export interface KbMethod {
  id: string;
  name: string;
  category: string;
  authors: string[];
  summary: string;
  sources: { cite: string; url: string | null; verified: boolean }[];
  rules: KbRule[];
}

export interface KbCase {
  id: string;
  retailer: string;
  geography: string;
  year: number | null;
  situation: string;
  intervention: string;
  result: string;
  reliability: string;
  caveats: string;
  evidence_ids: string[];
}

export interface KbStats {
  backend: string;
  documents: Record<string, number>;
  chunks: number;
  embed_model: string;
  embed_dim?: number;
}

const qs = (p: object) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) if (v !== undefined && v !== null && v !== "") u.set(k, String(v));
  return u.toString();
};

export const kb = {
  search: (p: KbSearchParams) => j<{ query: string; hits: KbHit[] }>(`/api/kb/search?${qs(p)}`),
  graph: (run = "latest") => j<KnowledgeGraph>(`/api/kb/graph?${qs({ run })}`),
  impact: (node: string, run = "latest") => j<KgImpact>(`/api/kb/graph/impact?${qs({ node, run })}`),
  evidence: (node: string, run = "latest") => j<KgEvidence>(`/api/kb/graph/evidence?${qs({ node, run })}`),
  methods: () => j<{ methods: KbMethod[]; cases: KbCase[] }>("/api/kb/methods"),
  stats: () => j<KbStats>("/api/kb/stats"),
};
