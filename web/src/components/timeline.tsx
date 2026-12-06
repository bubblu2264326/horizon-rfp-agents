"use client";

import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ChevronRight, Cpu, LoaderCircle, RotateCcw, ShieldCheck, TriangleAlert } from "lucide-react";
import type { RunEvent } from "@/lib/api";
import { NODE_LABEL } from "@/lib/run-stream";
import { AGENT_COLOR, agentOf, cn, secs } from "@/lib/ui";

/** A run-level event between steps: a retry, a resume after a restart, or the compliance report. */
interface Marker {
  key: number;
  marker: true;
  ev: RunEvent;
}

interface Step {
  marker?: false;
  key: number;
  node: string;
  start: number;
  end?: number;
  error?: string;
  logs: RunEvent[];
  calls: RunEvent[];
}

const MARKERS = new Set<RunEvent["type"]>(["run_resumed", "run_retry", "compliance"]);

function toSteps(events: RunEvent[]): (Step | Marker)[] {
  const steps: (Step | Marker)[] = [];
  let open: Step | null = null;
  for (const ev of events) {
    if (MARKERS.has(ev.type)) {
      if (ev.type !== "compliance" && open) {
        open.end ??= ev.ts; // the attempt that was running this step ended with it
        open.error ??= ev.type === "run_retry" ? "interrupted" : undefined;
        open = null;
      }
      steps.push({ key: ev.seq, marker: true, ev });
    } else if (ev.type === "node_start") {
      open = { key: ev.seq, node: ev.node!, start: ev.ts, logs: [], calls: [] };
      steps.push(open);
    } else if (ev.type === "node_end" && open) {
      open.end = ev.ts;
      open = null;
    } else if (ev.type === "node_error" && open) {
      open.error = ev.msg ?? "failed";
      open.end = ev.ts;
      open = null;
    } else if (ev.type === "log" && open) open.logs.push(ev);
    else if (ev.type === "llm_call" && open) open.calls.push(ev);
  }
  return steps;
}

export function Timeline({ events }: { events: RunEvent[] }) {
  const steps = useMemo(() => toSteps(events), [events]);
  if (!steps.length)
    return <p className="px-1 py-8 text-center text-sm text-muted">Waiting for the first agent to start…</p>;
  return (
    <ol className="relative space-y-1.5">
      <span className="absolute bottom-3 left-[15px] top-3 w-px bg-gradient-to-b from-line-strong via-line to-transparent" />
      <AnimatePresence initial={false}>
        {steps.map((s) => (s.marker ? <MarkerRow key={s.key} ev={s.ev} /> : <StepRow key={s.key} step={s} />))}
      </AnimatePresence>
    </ol>
  );
}

function MarkerRow({ ev }: { ev: RunEvent }) {
  const d = ev.data;
  const [Icon, color, title, body] =
    ev.type === "run_retry"
      ? [TriangleAlert, "text-warn", `Attempt ${d.attempt ?? 1} failed; retrying`, d.error ?? ev.msg]
      : ev.type === "run_resumed"
        ? [
            RotateCcw,
            "text-research",
            `Resumed on attempt ${d.attempt ?? 2}`,
            d.after_node ? `Carrying on after ${NODE_LABEL[d.after_node] ?? d.after_node}; finished steps are kept.` : "Starting again from the beginning.",
          ]
        : [
            ShieldCheck,
            "text-pass",
            "Compliance report written",
            [
              d.residency && `residency ${d.residency}`,
              d.human_review && `review ${String(d.human_review).replace(/_/g, " ")}`,
              d.policy_refusals != null && `${d.policy_refusals} refused call${d.policy_refusals === 1 ? "" : "s"}`,
            ]
              .filter(Boolean)
              .join(" · "),
          ];
  return (
    <motion.li
      layout
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      className="relative pl-9"
    >
      <span className="absolute left-[8px] top-3 grid size-[15px] place-items-center rounded-full bg-ink">
        <Icon className={cn("size-3.5", color)} />
      </span>
      <div className="rounded-lg px-3 py-2">
        <p className={cn("text-[13px] font-medium", color)}>{title}</p>
        {body && <p className="mt-0.5 line-clamp-2 text-[12px] text-muted">{body}</p>}
      </div>
    </motion.li>
  );
}

function StepRow({ step }: { step: Step }) {
  const [open, setOpen] = useState(false);
  const agent = agentOf(step.node);
  const color = AGENT_COLOR[agent];
  const running = step.end == null;
  const cost = step.calls.reduce((a, c) => a + (c.data.cache_hit ? 0 : (c.data.usd ?? 0)), 0);
  const cached = step.calls.filter((c) => c.data.cache_hit).length;
  const headline = step.logs[0]?.msg;
  return (
    <motion.li
      layout
      initial={{ opacity: 0, y: 10, filter: "blur(4px)" }}
      animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
      transition={{ type: "spring", stiffness: 260, damping: 26 }}
      className="relative pl-9"
    >
      <span
        className="absolute left-[9px] top-3.5 grid size-[13px] place-items-center rounded-full border bg-ink"
        style={{ borderColor: color }}
      >
        <span className={cn("size-[5px] rounded-full", running && "animate-ping")} style={{ background: color }} />
      </span>
      <button
        onClick={() => setOpen((o) => !o)}
        className="group w-full rounded-lg px-3 py-2.5 text-left transition-colors hover:bg-white/[0.03]"
      >
        <div className="flex items-center gap-2 text-[13px]">
          <span className={cn("font-medium", running ? "shimmer-text" : "text-fg")}>
            {NODE_LABEL[step.node] ?? step.node}
          </span>
          {running && <LoaderCircle className="size-3 animate-spin text-muted" />}
          <span className="ml-auto flex items-center gap-3 font-mono text-[11px] text-faint">
            {step.calls.length > 0 && (
              <span className="flex items-center gap-1">
                <Cpu className="size-3" />
                {step.calls.length}
                {cached > 0 && <span className="text-faint/70">({cached} cached)</span>}
              </span>
            )}
            {cost > 0 && <span>${cost.toFixed(4)}</span>}
            <span>{step.end ? secs(step.end - step.start) : "…"}</span>
          </span>
          <ChevronRight className={cn("size-3.5 text-faint transition-transform", open && "rotate-90")} />
        </div>
        {headline && <p className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-muted">{headline}</p>}
        {step.error && <p className="mt-1 text-[12px] text-fail">{step.error}</p>}
      </button>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="overflow-hidden"
          >
            <div className="mx-3 mb-2 space-y-1 rounded-lg border border-line bg-black/20 p-2.5 font-mono text-[11px]">
              {step.calls.length === 0 && <p className="text-faint">Deterministic step: no model calls.</p>}
              {step.calls.map((c) => (
                <div key={c.seq} className="flex items-center gap-3 text-muted">
                  <span className="w-40 truncate text-fg/80">{c.data.purpose}</span>
                  <span className="w-36 truncate">{c.data.model}</span>
                  <span className="w-24 text-right">
                    {(c.data.input_tokens ?? 0).toLocaleString()}→{(c.data.output_tokens ?? 0).toLocaleString()}
                  </span>
                  <span className="w-16 text-right">{c.data.cache_hit ? "cache" : `${c.data.latency_s}s`}</span>
                  {(c.data.repairs ?? 0) > 0 && <span className="text-warn">repair×{c.data.repairs}</span>}
                  {c.data.fallback && <span className="text-warn">fallback</span>}
                </div>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.li>
  );
}
