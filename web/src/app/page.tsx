"use client";

import Link from "next/link";
import { useState } from "react";
import { motion } from "motion/react";
import {
  ArrowRight,
  BookOpenCheck,
  Building2,
  CheckCircle2,
  ClipboardPaste,
  FileText,
  FileUp,
  Gauge,
  Globe2,
  Hash,
  Lock,
  Microscope,
  PenTool,
  Plus,
  ShieldCheck,
  UserCheck,
  Zap,
} from "lucide-react";
import { AppShell, GenerateButton, proposalName, proposalTitle, useRuns, useStartProposal } from "@/components/shell";
import { HeroOrbit } from "@/components/hero-orbit";
import { SectionHead, SpotlightCard } from "@/components/fx";
import type { RfpDoc, Run } from "@/lib/api";
import { useConfig, useRfp } from "@/lib/use-api";
import { AGENT_COLOR, ago, cn, kpiValue, residencyLabel, shortMarket, STATUS } from "@/lib/ui";

const EASE = [0.16, 1, 0.3, 1] as const;
/** Below-the-fold reveal: starts almost (not fully) transparent so print and full-page captures still show it. */
const reveal = (delay = 0) => ({
  initial: { opacity: 0.001, y: 12 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, amount: 0.1 },
  transition: { delay, duration: 0.55, ease: EASE },
});

export default function Home() {
  const { runs } = useRuns();
  const rfp = useRfp();
  const gates = useConfig()?.gates;
  const attention = (runs ?? []).filter((r) => r.status === "awaiting_approval" || r.status === "running" || r.status === "queued");

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl px-6 pb-24 md:px-10">
        {/* 1. What do you want to do? The agent animation sits top right on wide screens. */}
        <div className="grid items-center gap-x-10 lg:grid-cols-[minmax(0,1fr)_340px]">
          <div className="min-w-0">
        <motion.header initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5, ease: EASE }} className="pt-10">
          <h1 className="text-[28px] font-semibold tracking-tight md:text-[32px]">What are we pitching next?</h1>
          <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-muted">
            Give the agents a client&apos;s RFP. They research it, build the business case and write a CEO-ready deck; you review
            it before it goes anywhere.
          </p>
        </motion.header>

        <StartCard />
          </div>
          <motion.div
            initial={{ opacity: 0, scale: 0.96 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ delay: 0.15, duration: 0.8, ease: EASE }}
            className="hidden pt-10 lg:block"
          >
            <HeroOrbit gates={gates?.length} />
          </motion.div>
        </div>

        {/* 2. Anything waiting on you */}
        {attention.length > 0 && <Attention runs={attention} />}

        {/* 3. Recent proposals */}
        <section className="pt-12">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-[20px] font-semibold tracking-tight">Recent proposals</h2>
              <p className="mt-1 text-[13.5px] text-muted">Open one to read the recommendation, the slides and the review.</p>
            </div>
          </div>
          <ProposalTable runs={runs} />
        </section>

        {/* 4. The sample brief */}
        <section id="brief" className="scroll-mt-20 pt-16">
          <SectionHead
            eyebrow="Sample brief"
            title="Try it on Horizon Retail Group"
            body="The brief this system was built and tested on: a GCC grocer with weak forecasts, stockouts and waste. Use it as the starting point for a proposal, or replay the recorded run for free."
          />
          <ClientBrief rfp={rfp} />
        </section>

        {/* 5. How it works, for the curious */}
        <HowItWorks gates={gates} />
      </div>
    </AppShell>
  );
}

/** The primary action, big and obvious: give it a brief. Secondary: the sample, or a free instant demo. */
function StartCard() {
  const { start, busy } = useStartProposal();
  return (
    <motion.section
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.06, duration: 0.55, ease: EASE }}
      className="card mt-7 grid gap-5 p-5 md:grid-cols-[1fr_auto] md:items-center md:p-6"
    >
      <Link
        href="/new"
        className="group flex items-center gap-4 rounded-xl border border-dashed border-line-strong p-5 transition hover:border-brand/50 hover:bg-brand/[0.04]"
      >
        <span className="grid size-12 shrink-0 place-items-center rounded-xl border border-brand/25 bg-brand/10 text-brand transition group-hover:scale-105">
          <FileUp className="size-5" />
        </span>
        <span className="min-w-0">
          <span className="block text-[15.5px] font-medium">Paste or upload the client&apos;s RFP</span>
          <span className="mt-1 block text-[13px] leading-relaxed text-muted">
            PDF, Word or plain text. You check what the agents understood before anything is generated.
          </span>
        </span>
        <ArrowRight className="ml-auto hidden size-4 shrink-0 text-faint transition group-hover:translate-x-1 group-hover:text-brand sm:block" />
      </Link>
      <div className="flex flex-col gap-2 md:w-56">
        <Link
          href="/new"
          className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-brand px-4 text-[14px] font-medium text-[#fff] shadow-[0_8px_24px_-10px_#f0663a] transition hover:brightness-110"
        >
          <Plus className="size-4" /> New proposal
        </Link>
        <a
          href="#brief"
          className="inline-flex h-10 items-center justify-center gap-2 rounded-lg border border-line-strong px-4 text-[13.5px] text-fg transition hover:bg-white/[0.04]"
        >
          Try the sample brief
        </a>
        <button
          onClick={() => start("replay")}
          disabled={busy != null}
          className="inline-flex items-center justify-center gap-1.5 py-1 text-[12.5px] text-muted transition hover:text-fg disabled:opacity-50"
        >
          <Zap className="size-3.5" /> {busy === "replay" ? "Starting…" : "Instant demo (free)"}
        </button>
      </div>
      <p className="text-[12px] text-faint md:col-span-2">
        The evidence base is strongest for retail and grocery supply chains; briefs from other industries run with a lower-confidence
        flag.
      </p>
    </motion.section>
  );
}

/** Proposals that need the user: waiting for their review, or still being built. */
function Attention({ runs }: { runs: Run[] }) {
  return (
    <motion.section initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.12, duration: 0.5, ease: EASE }} className="pt-10">
      <h2 className="flex items-center gap-2 text-[15px] font-semibold">
        <span className="size-2 rounded-full bg-warn" /> Needs your attention
      </h2>
      <div className="mt-3 space-y-2">
        {runs.map((r) => {
          const review = r.status === "awaiting_approval";
          return (
            <Link
              key={r.id}
              href={`/runs/${r.id}`}
              className="group card flex items-center gap-4 px-4 py-3 transition hover:border-line-strong"
            >
              <span className={cn("size-2 shrink-0 rounded-full", STATUS[r.status]?.dot)} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-medium">{proposalName(r)}</span>
                <span className="block truncate text-[12.5px] text-muted">{review ? proposalTitle(r) : `Started ${ago(r.created)}`}</span>
              </span>
              {!review && (
                <span className="hidden h-1 w-28 overflow-hidden rounded-full bg-white/[0.08] sm:block">
                  <span className="block h-full w-1/3 animate-[shimmer_1.6s_linear_infinite] rounded-full bg-brand" />
                </span>
              )}
              <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11.5px]", STATUS[r.status]?.pill)}>{STATUS[r.status]?.label}</span>
              <span className="flex shrink-0 items-center gap-1 text-[13px] font-medium text-brand">
                {review ? "Review and release" : "Watch"}
                <ArrowRight className="size-3.5 transition group-hover:translate-x-0.5" />
              </span>
            </Link>
          );
        })}
      </div>
    </motion.section>
  );
}

type Filter = "all" | "ready" | "review" | "active" | "stopped";
const FILTERS: { key: Filter; label: string; match: (r: Run) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "ready", label: "Ready", match: (r) => r.status === "succeeded" },
  { key: "review", label: "Awaiting review", match: (r) => r.status === "awaiting_approval" },
  { key: "active", label: "In progress", match: (r) => r.status === "running" || r.status === "queued" },
  { key: "stopped", label: "Failed or stopped", match: (r) => ["failed", "cancelled", "rejected"].includes(r.status) },
];
const ROWS = 6;

/** Scannable rows: who it's for first, then its answer, status, checks and age. */
function ProposalTable({ runs }: { runs: Run[] | null }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [all, setAll] = useState(false);
  if (runs == null) return <div className="card mt-5 h-72 animate-pulse" />;
  if (!runs.length)
    return (
      <div className="card mt-5 flex flex-col items-center gap-3 p-10 text-center">
        <FileText className="size-6 text-faint" />
        <p className="text-[14px]">No proposals yet</p>
        <p className="max-w-sm text-[13px] text-muted">Start one above, or run the free demo to see a finished proposal in seconds.</p>
      </div>
    );
  const counts = Object.fromEntries(FILTERS.map((f) => [f.key, runs.filter(f.match).length])) as Record<Filter, number>;
  const matching = runs.filter(FILTERS.find((f) => f.key === filter)!.match);
  const shown = all ? matching : matching.slice(0, ROWS);
  return (
    <>
      <div className="mt-4 flex flex-wrap gap-1.5">
        {FILTERS.filter((f) => f.key === "all" || counts[f.key] > 0).map((f) => (
          <button
            key={f.key}
            onClick={() => setFilter(f.key)}
            className={cn(
              "rounded-full border px-3 py-1 text-[12.5px] transition",
              filter === f.key ? "border-line-strong bg-white/[0.07] text-fg" : "border-line text-muted hover:text-fg",
            )}
          >
            {f.label} <span className="font-mono text-faint">{counts[f.key]}</span>
          </button>
        ))}
      </div>
      <div className="card mt-3 overflow-hidden">
        <div className="hidden grid-cols-[minmax(0,1fr)_130px_90px_70px_90px] gap-4 border-b border-line px-5 py-2.5 text-[11.5px] font-medium uppercase tracking-[0.06em] text-faint md:grid">
          <span>Proposal</span>
          <span>Status</span>
          <span className="text-right">Checks</span>
          <span className="text-right">Slides</span>
          <span className="text-right">Created</span>
        </div>
        {shown.map((r, i) => {
          const s = r.summary ?? {};
          const ok = s.gates_total && s.gates_passed === s.gates_total;
          return (
            <motion.div key={r.id} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: Math.min(i, 8) * 0.03 }}>
              <Link
                href={`/runs/${r.id}`}
                className="group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 border-b border-line px-5 py-3 transition last:border-b-0 hover:bg-white/[0.03] md:grid-cols-[minmax(0,1fr)_130px_90px_70px_90px]"
              >
                <span className="min-w-0">
                  <span className="flex items-center gap-2">
                    <span className="truncate text-[14px] font-medium group-hover:text-brand">{proposalName(r)}</span>
                    {r.kind === "revised" && <span className="shrink-0 rounded bg-strategy/10 px-1.5 text-[11px] text-strategy">client change</span>}
                    {r.mode === "replay" && <span className="shrink-0 rounded bg-white/5 px-1.5 text-[11px] text-muted">demo</span>}
                  </span>
                  <span className="mt-0.5 block truncate text-[12.5px] text-muted">
                    {s.revision_note ? `Change: ${s.revision_note}` : proposalTitle(r)}
                  </span>
                </span>
                <span>
                  <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[12px]", STATUS[r.status]?.pill)}>
                    <span className={cn("size-1.5 rounded-full", STATUS[r.status]?.dot)} />
                    {STATUS[r.status]?.label}
                  </span>
                </span>
                <span className={cn("hidden text-right font-mono text-[13px] md:block", s.gates_total ? (ok ? "text-pass" : "text-warn") : "text-faint")}>
                  {s.gates_total ? `${s.gates_passed}/${s.gates_total}` : "–"}
                </span>
                <span className="hidden text-right font-mono text-[13px] text-muted md:block">{s.slides ?? "–"}</span>
                <span className="hidden text-right text-[12.5px] text-faint md:block">{ago(r.created)}</span>
              </Link>
            </motion.div>
          );
        })}
        {!shown.length && <p className="px-5 py-6 text-[13px] text-faint">No proposals in this view.</p>}
      </div>
      {matching.length > ROWS && (
        <button onClick={() => setAll((v) => !v)} className="mt-3 text-[13px] text-muted transition hover:text-fg">
          {all ? "Show fewer" : `Show all ${matching.length}`}
        </button>
      )}
    </>
  );
}

const STEPS = [
  { icon: ClipboardPaste, title: "Give it the brief", body: "Paste or upload the RFP; check what it understood and fill any gaps." },
  { icon: Microscope, title: "Agents build it", body: "Research, business case and deck, with every claim and number checked." },
  { icon: UserCheck, title: "You review and release", body: "Read it with every source one click away, then approve it." },
];

const AGENTS = [
  {
    key: "research" as const,
    icon: Microscope,
    name: "Research & Analysis",
    does: "Breaks the brief into root causes and checks every claim against a real source. A claim whose quote can't be found word for word is dropped.",
  },
  {
    key: "strategy" as const,
    icon: PenTool,
    name: "Strategy & Storyboarding",
    does: "Writes the one-line answer, the storyline, then two-column slides. Every number comes from the business-case calculations, never typed by the model.",
  },
  {
    key: "qa" as const,
    icon: ShieldCheck,
    name: "Engagement Lead & QA",
    does: "Runs the quality gates, fact-checks every claim twice, then reviews the deck as a tough Partner and as the client's CEO.",
  },
];

const GUARDS = [
  { icon: BookOpenCheck, title: "Sourced, not invented", body: "Every fact carries an exact quote from its source." },
  { icon: Hash, title: "Numbers from code", body: "Calculations are done in code; a model typing a number fails the deck." },
  { icon: Gauge, title: "Honest about targets", body: "Each target is rated Realistic, Stretch or Unrealistic against evidence." },
  { icon: Lock, title: "Stays in scope", body: "Budget cap and excluded work are enforced, not hoped for." },
];

/** The explanation, moved to the end: how a proposal is made and what keeps it honest. */
function HowItWorks({ gates }: { gates?: { kind: string }[] }) {
  return (
    <section className="pt-20">
      <SectionHead eyebrow="How it works" title="A consulting team of three agents" />
      <motion.ol {...reveal()} className="mt-6 grid gap-2 sm:grid-cols-3">
        {STEPS.map((s, i) => (
          <li key={s.title} className="card flex items-start gap-3 p-4">
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-brand/10 font-mono text-[12px] text-brand">{i + 1}</span>
            <span>
              <span className="block text-[14px] font-medium">{s.title}</span>
              <span className="mt-0.5 block text-[12.5px] leading-relaxed text-muted">{s.body}</span>
            </span>
          </li>
        ))}
      </motion.ol>
      <div className="mt-8">
        <div className="grid gap-3 md:grid-cols-3">
          {AGENTS.map((a, i) => (
            <motion.div key={a.key} {...reveal(i * 0.07)} className="h-full">
              <SpotlightCard className="flex h-full flex-col gap-4 p-5" color={`${AGENT_COLOR[a.key]}14`} edge={`${AGENT_COLOR[a.key]}aa`}>
                <span
                  className="grid size-10 shrink-0 place-items-center rounded-xl border"
                  style={{ borderColor: `${AGENT_COLOR[a.key]}40`, background: `${AGENT_COLOR[a.key]}12` }}
                >
                  <a.icon className="size-5" style={{ color: AGENT_COLOR[a.key] }} />
                </span>
                <span>
                  <span className="block text-[15px] font-medium">{a.name}</span>
                  <span className="mt-1 block text-[13px] leading-relaxed text-muted">{a.does}</span>
                  {a.key === "qa" && gates && (
                    <span className="mt-2 block text-[12px] text-faint">
                      {gates.length} checks: {gates.filter((g) => g.kind === "code").length} decided by code,{" "}
                      {gates.filter((g) => g.kind !== "code").length} by AI judges.
                    </span>
                  )}
                </span>
              </SpotlightCard>
            </motion.div>
          ))}
        </div>
      </div>
      <div className="mt-10 grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-4">
        {GUARDS.map((g, i) => (
          <motion.div key={g.title} {...reveal(i * 0.05)} className="flex gap-3">
            <g.icon className="mt-0.5 size-4 shrink-0 text-brand" />
            <div>
              <p className="text-[13.5px] font-medium">{g.title}</p>
              <p className="mt-1 text-[12.5px] leading-relaxed text-muted">{g.body}</p>
            </div>
          </motion.div>
        ))}
      </div>
    </section>
  );
}

function ClientBrief({ rfp }: { rfp: RfpDoc | null }) {
  const { start, busy } = useStartProposal();
  if (!rfp) return <div className="card mt-8 h-80 animate-pulse" />;
  const p = rfp.profile ?? {};
  const facts = [
    p.stores && `${p.stores} stores`,
    p.distribution_centres && `${p.distribution_centres} warehouses`,
    p.skus && `${p.skus.toLocaleString()} products`,
    p.suppliers && `${p.suppliers} suppliers`,
  ].filter(Boolean) as string[];
  return (
    <motion.div {...reveal()} className="card mt-8 overflow-hidden">
      <div className="flex flex-wrap items-start gap-4 border-b border-line p-6">
        <span className="grid size-11 place-items-center rounded-xl border border-line-strong bg-white/[0.03]">
          <Building2 className="size-5 text-muted" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[18px] font-semibold">{rfp.client}</p>
          <p className="mt-0.5 text-[13px] text-muted">
            {p.sector} · ${p.revenue_usd_m}M revenue
          </p>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {facts.map((f) => (
              <span key={f} className="rounded-full border border-line px-2.5 py-0.5 text-[11px] text-muted">
                {f}
              </span>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <RegionChip rfp={rfp} />
          <span className="rounded-full border border-line px-2.5 py-1 font-mono text-[11px] text-faint">RFP {rfp.version}</span>
        </div>
      </div>

      <div className="grid lg:grid-cols-[1.3fr_1fr]">
        <div className="border-b border-line p-6 lg:border-b-0 lg:border-r">
          <p className="text-[12px] font-medium text-muted">What they want in 3 years</p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[420px] text-[13px]">
              <thead>
                <tr className="text-left text-[11px] text-faint">
                  <th className="pb-2 font-normal">Measure</th>
                  <th className="pb-2 text-right font-normal">Today</th>
                  <th className="pb-2 text-right font-normal">Target</th>
                </tr>
              </thead>
              <tbody>
                {rfp.kpis.map((k) => (
                  <tr key={k.id} className="border-t border-line">
                    <td className="py-2 pr-3">{k.name}</td>
                    <td className="py-2 text-right font-mono text-muted">{kpiValue(k.today, k.unit)}</td>
                    <td className="py-2 text-right font-mono">{kpiValue(k.target, k.unit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="flex flex-col p-6">
          <p className="text-[12px] font-medium text-muted">Rules the proposal must respect</p>
          <ul className="mt-3 space-y-2.5">
            {(rfp.constraints ?? []).map((c) => (
              <li key={c.id} className="flex gap-2.5 text-[13px] leading-snug">
                <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-brand" />
                {c.text}
              </li>
            ))}
          </ul>
          <div className="mt-auto flex flex-wrap gap-2 pt-6">
            <GenerateButton size="sm" label="Use this brief" />
            <button
              onClick={() => start("replay")}
              disabled={busy != null}
              className="inline-flex items-center gap-1.5 rounded-xl border border-line px-3 py-2 text-[12px] text-muted transition hover:bg-white/[0.04] hover:text-fg disabled:opacity-50"
            >
              <Zap className="size-3.5" /> Instant demo (free)
            </button>
          </div>
        </div>
      </div>
    </motion.div>
  );
}

/**
 * "Region: GCC (KSA + UAE)" from the brief, plus where this engine processes data by default. The two differ: a GCC brief
 * can still run on the global profile (models outside the GCC), and the chip says so rather than implying residency.
 */
function RegionChip({ rfp }: { rfp: RfpDoc }) {
  const res = useConfig()?.residency;
  if (!rfp.region && !res) return null;
  const r = res ? residencyLabel(res.profile, res.home_region) : null;
  const markets = rfp.profile?.markets?.map(shortMarket).join(" + ");
  return (
    <span
      title={res?.description}
      className="inline-flex flex-wrap items-center gap-x-1.5 rounded-full border border-research/25 bg-research/[0.06] px-2.5 py-1 text-[11px] text-research"
    >
      <Globe2 className="size-3" />
      {rfp.region && `Region: ${rfp.region}${markets ? ` (${markets})` : ""}`}
      {r && (
        <span className={rfp.region ? "text-research/70" : undefined}>
          {rfp.region ? "· " : ""}AI processing: {r.name}
          {r.where ? `, ${r.where}` : ""}
        </span>
      )}
    </span>
  );
}

