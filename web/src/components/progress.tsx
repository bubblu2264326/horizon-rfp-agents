"use client";

import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, LoaderCircle, RotateCcw, ShieldCheck, Sparkles } from "lucide-react";
import { STEP_COPY, type StreamState } from "@/lib/run-stream";
import { AGENT_COLOR, agentOf, cn, secs } from "@/lib/ui";
import { PipelineGraph } from "./pipeline-graph";
import { Timeline } from "./timeline";

const MAIN = ["intake", "research", "storyboard", "skeleton_review", "write_slides", "qa", "finalize"];

/** The view while a proposal is being built: where it is, what it is doing, and what it has produced so far. */
export function BuildProgress({ s, elapsed }: { s: StreamState; elapsed: number }) {
  const [technical, setTechnical] = useState(true); // the agent graph is the clearest view of the run: on by default

  // Fixing rounds only appear once the reviewers actually send work back.
  const steps = useMemo(() => {
    const list = [...MAIN];
    for (const extra of ["research_address", "revise"])
      if (s.nodes[extra]) list.splice(list.indexOf("finalize"), 0, extra);
    return list;
  }, [s.nodes]);

  const latestMsg = useMemo(() => {
    const out: Record<string, string> = {};
    for (const e of s.events) if (e.node && e.msg && (e.type === "log" || e.type === "node_end")) out[e.node] = e.msg;
    return out;
  }, [s.events]);

  const done = steps.filter((k) => s.nodes[k]?.state === "done").length;
  const pct = Math.min(100, Math.round(((done + (s.active ? 0.5 : 0)) / steps.length) * 100));
  const round = s.gates.length;

  return (
    <div className="grid gap-6 lg:grid-cols-[1.1fr_1fr]">
      <section className="card p-5 md:p-6">
        <div className="flex items-baseline justify-between gap-4">
          <p className="text-[15px] font-medium">Building your proposal</p>
          <p className="font-mono text-[12px] text-muted">
            {secs(elapsed)} <span className="text-faint">· usually 2–5 min</span>
          </p>
        </div>
        <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <motion.div
            className="h-full rounded-full bg-gradient-to-r from-research via-strategy to-qa"
            animate={{ width: `${Math.max(4, pct)}%` }}
            transition={{ type: "spring", stiffness: 60, damping: 18 }}
          />
        </div>

        <ol className="mt-6 space-y-1">
          {steps.map((k) => {
            const n = s.nodes[k];
            const state = n?.state ?? "idle";
            const copy = STEP_COPY[k];
            const color = AGENT_COLOR[agentOf(k)];
            const active = state === "running";
            return (
              <motion.li key={k} layout className={cn("relative flex gap-3 rounded-xl px-3 py-2.5", active && "bg-white/[0.04]")}>
                <span className="relative mt-0.5 grid size-6 shrink-0 place-items-center">
                  {state === "done" ? (
                    <motion.span
                      initial={{ scale: 0 }}
                      animate={{ scale: 1 }}
                      className="grid size-6 place-items-center rounded-full bg-pass/15 text-pass"
                    >
                      <Check className="size-3.5" />
                    </motion.span>
                  ) : active ? (
                    <span className="grid size-6 place-items-center rounded-full" style={{ background: `${color}22`, color }}>
                      <LoaderCircle className="size-3.5 animate-spin" />
                    </span>
                  ) : state === "error" ? (
                    <span className="grid size-6 place-items-center rounded-full bg-fail/15 text-[11px] text-fail">!</span>
                  ) : (
                    <span className="size-2 rounded-full bg-white/15" />
                  )}
                </span>
                <div className="min-w-0 flex-1">
                  <p className={cn("text-[13.5px]", state === "idle" ? "text-faint" : "text-fg")}>
                    {copy?.title ?? k}
                    {k === "qa" && round > 1 && <span className="ml-2 text-[11px] text-muted">round {round}</span>}
                    {state === "done" && n?.lastDuration != null && (
                      <span className="ml-2 font-mono text-[11px] text-faint">{secs(n.lastDuration)}</span>
                    )}
                  </p>
                  <AnimatePresence initial={false}>
                    {(active || (state === "done" && latestMsg[k])) && (
                      <motion.p
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        className={cn("mt-0.5 text-[12px] leading-relaxed", active ? "text-muted" : "text-faint")}
                      >
                        {active ? (
                          <span className="shimmer-text">{copy?.doing}</span>
                        ) : (
                          latestMsg[k]
                        )}
                      </motion.p>
                    )}
                  </AnimatePresence>
                </div>
              </motion.li>
            );
          })}
        </ol>
        {s.recoveries.length > 0 && (
          <p className="mt-4 flex items-start gap-2 border-t border-line pt-3 text-[12px] text-muted">
            <RotateCcw className="mt-0.5 size-3.5 shrink-0 text-research" />
            <RecoveryNote n={s.recoveries.filter((r) => r.kind === "retry").length} />
          </p>
        )}
        {s.compliance && (
          <p className="mt-3 flex items-center gap-2 text-[12px] text-pass">
            <ShieldCheck className="size-3.5" /> Compliance report written
            {s.compliance.human_review === "awaiting_approval" && <span className="text-warn">· waiting for a named reviewer</span>}
          </p>
        )}
      </section>

      <div className="space-y-6">
        <section className="card p-5 md:p-6">
          <p className="flex items-center gap-2 text-[12px] font-medium text-muted">
            <Sparkles className="size-3.5 text-strategy" /> The answer taking shape
          </p>
          {s.storyline ? (
            <>
              <motion.p
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                className="mt-3 text-[15px] leading-relaxed"
              >
                {s.storyline.governing_thought}
              </motion.p>
              <ol className="mt-5 space-y-1.5 border-t border-line pt-4">
                {(s.draft ?? s.storyline.slides).map((sl, i) => (
                  <motion.li
                    key={sl.id + (s.draft ? "-d" : "")}
                    initial={{ opacity: 0, x: -6 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: i * 0.03 }}
                    className="flex gap-3 text-[12.5px]"
                  >
                    <span className="w-5 shrink-0 text-right font-mono text-faint">{i + 1}</span>
                    <span className="text-muted">{sl.title}</span>
                  </motion.li>
                ))}
              </ol>
            </>
          ) : (
            <p className="mt-3 text-[13px] leading-relaxed text-faint">
              The one-line answer and the slide outline appear here as soon as the Strategy agent drafts them.
            </p>
          )}
        </section>

        <button
          role="switch"
          aria-checked={technical}
          onClick={() => setTechnical((t) => !t)}
          className={cn(
            "flex w-full items-center justify-between gap-3 rounded-xl border px-4 py-3 text-left text-[12.5px] transition",
            technical ? "border-brand/40 bg-brand/[0.05] text-fg" : "border-line text-muted hover:bg-white/[0.03] hover:text-fg",
          )}
        >
          <span>
            <span className="font-medium">Agent graph and event log</span>
            <span className="block text-[11.5px] text-faint">
              {technical ? "Shown below: which agent is working and every step it logs" : "Hidden: turn on to watch the agents step by step"}
            </span>
          </span>
          <span className="flex items-center gap-2 text-[11px]">
            <span className={technical ? "text-brand" : "text-faint"}>{technical ? "On" : "Off"}</span>
            <span className={cn("relative h-5 w-9 rounded-full transition", technical ? "bg-brand" : "bg-white/10")}>
              <span className={cn("absolute top-0.5 size-4 rounded-full bg-[#fff] shadow transition-all", technical ? "left-[18px]" : "left-0.5")} />
            </span>
          </span>
        </button>
      </div>

      <AnimatePresence>
        {technical && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="space-y-6 overflow-hidden lg:col-span-2"
          >
            <div className="card overflow-hidden p-2">
              <PipelineGraph nodes={s.nodes} active={s.active} />
            </div>
            <section className="card p-4">
              <Timeline events={s.events} />
            </section>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function RecoveryNote({ n }: { n: number }) {
  return (
    <span>
      {n ? `${n} ${n === 1 ? "retry" : "retries"} so far.` : "Picked up again after a restart."} The engine restarts failed attempts on
      its own and keeps the steps already finished.
    </span>
  );
}
