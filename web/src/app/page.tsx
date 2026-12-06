"use client";

import { useEffect, useState } from "react";
import { motion } from "motion/react";
import { BookOpenCheck, FileStack, Gauge, Hash, Layers, Microscope, PenTool, ShieldCheck } from "lucide-react";
import { AppShell, StartRunButton } from "@/components/shell";
import { PipelineGraph } from "@/components/pipeline-graph";
import { api, type AppConfig } from "@/lib/api";
import { AGENT_COLOR } from "@/lib/ui";

const AGENTS = [
  {
    key: "research" as const,
    icon: Microscope,
    name: "Research & Analysis",
    does: "Builds the issue tree and levers. Every claim carries a verbatim quote that is string-matched against a cached source; unverified claims are dropped.",
  },
  {
    key: "strategy" as const,
    icon: PenTool,
    name: "Strategy & Storyboarding",
    does: "Writes the governing thought, a ghost deck, then two-column slides. Numbers are written only as fact keys from the business-case engine, never typed.",
  },
  {
    key: "qa" as const,
    icon: ShieldCheck,
    name: "Engagement Lead & QA",
    does: "Runs 12 gates (10 in code), then a Partner and a client-CEO critique on a different model family. Issues route back to the owning agent, capped at two rounds.",
  },
];

const GUARDS = [
  { icon: BookOpenCheck, title: "Quote-anchored grounding", body: "Claims survive only if the quote is found in the source." },
  { icon: Hash, title: "No free-typed numbers", body: "A digit typed by a model fails the deck. Numbers come from code." },
  { icon: Gauge, title: "Realism computed, not judged", body: "Target vs evidence ratio decides Realistic, Stretch or Unrealistic." },
  { icon: Layers, title: "Scope & constraints in code", body: "ERP/POS replacement and cap breaches are caught by regex and arithmetic." },
];

export default function Home() {
  const [cfg, setCfg] = useState<AppConfig | null>(null);
  useEffect(() => {
    api.config().then(setCfg).catch(() => {});
  }, []);
  return (
    <AppShell>
      <div className="mx-auto max-w-6xl px-6 pb-24 pt-14 md:px-10">
        <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6 }}>
          <p className="inline-flex items-center gap-2 rounded-full border border-line bg-white/[0.03] px-3 py-1 text-[11px] text-muted">
            <span className="size-1.5 rounded-full bg-pass" /> Horizon Retail Group · AI-enabled transformation RFP
          </p>
          <h1 className="mt-5 max-w-3xl text-4xl font-semibold leading-[1.1] tracking-tight md:text-[52px]">
            From RFP to a{" "}
            <span className="bg-gradient-to-r from-brand via-[#f59e6b] to-strategy bg-clip-text text-transparent">CEO-grade deck</span>, with
            every number traced.
          </h1>
          <p className="mt-5 max-w-2xl text-[15px] leading-relaxed text-muted">
            Three grounded agents hand off through typed contracts in a fixed graph. Code owns the arithmetic, the
            evidence check and the gates; models own the reasoning and the writing.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            <StartRunButton mode="live" />
            <StartRunButton mode="replay" />
            {cfg && (
              <span className="ml-2 font-mono text-[11px] text-faint">
                {cfg.models.strategy.model} writes · {cfg.models.judge.model} judges · budget ${cfg.budget_usd}/run
              </span>
            )}
          </div>
        </motion.div>

        <motion.section
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.15, duration: 0.6 }}
          className="card mt-14 overflow-hidden p-2"
        >
          <div className="flex items-center justify-between px-3 pt-2 text-[11px] uppercase tracking-[0.08em] text-faint">
            <span>Orchestration graph</span>
            <span className="flex gap-4 normal-case tracking-normal">
              {(["research", "strategy", "qa", "system"] as const).map((a) => (
                <span key={a} className="flex items-center gap-1.5">
                  <span className="size-1.5 rounded-full" style={{ background: AGENT_COLOR[a] }} />
                  {a === "qa" ? "QA" : a[0].toUpperCase() + a.slice(1)}
                </span>
              ))}
            </span>
          </div>
          <PipelineGraph />
        </motion.section>

        <div className="mt-6 grid gap-4 md:grid-cols-3">
          {AGENTS.map((a, i) => (
            <motion.div
              key={a.key}
              initial={{ opacity: 0, y: 16 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.25 + i * 0.08 }}
              whileHover={{ y: -2 }}
              className="card group relative overflow-hidden p-5"
            >
              <span
                className="pointer-events-none absolute -right-10 -top-10 size-32 rounded-full opacity-20 blur-2xl transition-opacity group-hover:opacity-40"
                style={{ background: AGENT_COLOR[a.key] }}
              />
              <a.icon className="size-5" style={{ color: AGENT_COLOR[a.key] }} />
              <p className="mt-3 text-[15px] font-medium">{a.name}</p>
              <p className="mt-2 text-[13px] leading-relaxed text-muted">{a.does}</p>
              {cfg && (
                <p className="mt-4 font-mono text-[11px] text-faint">
                  {a.key === "qa" ? cfg.models.judge.model : cfg.models[a.key].model}
                </p>
              )}
            </motion.div>
          ))}
        </div>

        <div className="mt-14 grid gap-x-8 gap-y-6 md:grid-cols-4">
          {GUARDS.map((g, i) => (
            <motion.div key={g.title} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.45 + i * 0.06 }}>
              <g.icon className="size-4 text-brand" />
              <p className="mt-2 text-[13px] font-medium">{g.title}</p>
              <p className="mt-1 text-[12px] leading-relaxed text-muted">{g.body}</p>
            </motion.div>
          ))}
        </div>

        <p className="mt-16 flex items-center gap-2 text-[12px] text-faint">
          <FileStack className="size-3.5" /> Output: a 16:9 PowerPoint deck with native charts, a trace page linking each requirement to its
          evidence and slide, and a change report when a requirement is revised.
        </p>
      </div>
    </AppShell>
  );
}
