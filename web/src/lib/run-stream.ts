"use client";

import { useEffect, useReducer, useRef } from "react";
import { api, type Agent, type Gate, type Issue, type RunEvent, type RunStatus } from "./api";

export type NodeState = "idle" | "running" | "done" | "error";

export interface NodeInfo {
  state: NodeState;
  visits: number;
  lastDuration?: number;
  agent?: Agent;
}

export interface LlmCall {
  seq: number;
  agent: string;
  purpose: string;
  model: string;
  provider: string;
  input_tokens: number;
  output_tokens: number;
  usd: number;
  list_usd: number;
  latency_s: number;
  cache_hit: boolean;
  repairs: number;
  fallback: boolean;
  saved_usd?: number;
}

type SlideStub = { id: string; title: string; takeaway?: string; chart?: string | null };

export interface StreamState {
  events: RunEvent[];
  nodes: Record<string, NodeInfo>;
  active: string | null;
  status: RunStatus | "connecting";
  gates: { round: number; gates: Gate[]; issues: Issue[] }[];
  calls: LlmCall[];
  usd: number;
  listUsd: number;
  tokens: { input: number; output: number };
  started?: number;
  ended?: number;
  storyline?: { governing_thought: string; slides: SlideStub[] };
  draft?: SlideStub[];
  verdicts: { verdict: string; issues: Issue[] }[];
  error?: string;
}

const initial: StreamState = {
  events: [],
  nodes: {},
  active: null,
  status: "connecting",
  gates: [],
  calls: [],
  usd: 0,
  listUsd: 0,
  tokens: { input: 0, output: 0 },
  verdicts: [],
};

type Action = { type: "event"; ev: RunEvent } | { type: "reset" } | { type: "eof" };

function reduce(s: StreamState, a: Action): StreamState {
  if (a.type === "reset") return initial;
  if (a.type === "eof") return s.status === "running" || s.status === "connecting" ? { ...s, status: "succeeded" } : s;
  const ev = a.ev;
  if (s.events.length && ev.seq <= s.events[s.events.length - 1].seq) return s; // replayed duplicate
  const next: StreamState = { ...s, events: [...s.events, ev] };
  const node = ev.node ?? "";
  const d = ev.data;
  switch (ev.type) {
    case "run_start":
      next.status = "running";
      next.started = ev.ts;
      break;
    case "run_end":
      next.status = d.status ?? "failed";
      next.ended = ev.ts;
      next.active = null;
      if (d.error) next.error = d.error;
      break;
    case "node_start": {
      const prev = s.nodes[node] ?? { state: "idle", visits: 0 };
      next.nodes = { ...s.nodes, [node]: { ...prev, state: "running", visits: prev.visits + 1, agent: d.agent } };
      next.active = node;
      break;
    }
    case "node_end": {
      const prev = s.nodes[node] ?? { state: "idle", visits: 1 };
      next.nodes = { ...s.nodes, [node]: { ...prev, state: "done", lastDuration: d.duration_s } };
      if (s.active === node) next.active = null;
      break;
    }
    case "node_error": {
      const prev = s.nodes[node] ?? { state: "idle", visits: 1 };
      next.nodes = { ...s.nodes, [node]: { ...prev, state: "error" } };
      next.error = ev.msg ?? "node failed";
      break;
    }
    case "llm_call": {
      const c = { seq: ev.seq, agent: node, ...d } as LlmCall;
      next.calls = [...s.calls, c];
      if (!c.cache_hit) {
        next.usd = s.usd + c.usd;
        next.listUsd = s.listUsd + c.list_usd;
        next.tokens = { input: s.tokens.input + c.input_tokens, output: s.tokens.output + c.output_tokens };
      }
      break;
    }
    case "log":
      if (node === "qa" && d.gates) next.gates = [...s.gates, { round: d.round ?? s.gates.length + 1, gates: d.gates, issues: d.issues ?? [] }];
      if (node === "storyboard" && d.slides) next.storyline = { governing_thought: d.governing_thought ?? "", slides: d.slides };
      if (node === "write_slides" && d.slides) next.draft = d.slides;
      if (node === "skeleton_review") next.verdicts = [...s.verdicts, { verdict: d.verdict ?? "REVISE", issues: d.issues ?? [] }];
      break;
  }
  return next;
}

/** Subscribe to a run's event stream. Resumes from the last seen event on reconnect. */
export function useRunStream(runId: string | null) {
  const [state, dispatch] = useReducer(reduce, initial);
  const lastSeq = useRef(-1);

  useEffect(() => {
    dispatch({ type: "reset" });
    lastSeq.current = -1;
    if (!runId) return;
    const es = new EventSource(api.eventsUrl(runId));
    const onEvent = (m: MessageEvent) => {
      const ev = JSON.parse(m.data) as RunEvent;
      lastSeq.current = ev.seq;
      dispatch({ type: "event", ev });
    };
    const types = ["run_start", "run_end", "node_start", "node_end", "node_error", "log", "llm_call"];
    types.forEach((t) => es.addEventListener(t, onEvent));
    es.addEventListener("eof", () => {
      dispatch({ type: "eof" });
      es.close();
    });
    return () => es.close();
  }, [runId]);

  return state;
}

export const AGENT_LABEL: Record<Agent, string> = {
  research: "Research & Analysis",
  strategy: "Strategy & Storyboarding",
  qa: "Engagement Lead & QA",
  system: "Orchestrator",
};

export const NODE_LABEL: Record<string, string> = {
  intake: "Intake",
  research: "Research",
  storyboard: "Storyboard",
  skeleton_review: "Storyline review",
  write_slides: "Write slides",
  qa: "QA gates + critics",
  research_address: "Research addendum",
  revise: "Revise",
  finalize: "Finalize",
};

export const NODE_BLURB: Record<string, string> = {
  intake: "Parse RFP, compute business case, register facts",
  research: "Issue tree, levers, evidence-anchored claims",
  storyboard: "Governing thought and ghost deck",
  skeleton_review: "Partner checks the storyline before writing",
  write_slides: "Two-column slides, numbers as fact keys",
  qa: "12 gates · Partner & CEO critique",
  research_address: "Research answers evidence gaps",
  revise: "Targeted rewrites of flagged slides",
  finalize: "Render deck, trace and change report",
};

/** How each step reads to someone who has never seen the pipeline. */
export const STEP_COPY: Record<string, { title: string; doing: string }> = {
  intake: { title: "Reading the client brief", doing: "Extracting targets, constraints and requirements; computing the business case" },
  research: { title: "Researching root causes", doing: "Building the issue tree and checking every claim against its source" },
  storyboard: { title: "Drafting the storyline", doing: "Writing the one-line answer and the outline of every slide" },
  skeleton_review: { title: "Partner reviews the storyline", doing: "A senior reviewer checks the argument before any slide is written" },
  write_slides: { title: "Writing the slides", doing: "Two-column slides; every number comes from the calculations, never typed" },
  qa: { title: "Quality checks and critique", doing: "Automatic checks, then a Partner and a client-CEO review" },
  research_address: { title: "Filling evidence gaps", doing: "Research answers the reviewers' questions" },
  revise: { title: "Fixing what reviewers flagged", doing: "Rewriting only the slides with issues" },
  finalize: { title: "Packaging the deck", doing: "PowerPoint, evidence trail and change report" },
};
