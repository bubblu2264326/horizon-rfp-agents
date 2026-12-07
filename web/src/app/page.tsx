"use client";

import Link from "next/link";
import { useState } from "react";
import { motion } from "motion/react";
import {
  ArrowRight,
  ArrowUpRight,
  BookOpenCheck,
  Building2,
  ClipboardPaste,
  Info,
  UserCheck,
  Globe2,
  CheckCircle2,
  FileText,
  Gauge,
  Hash,
  Lock,
  Microscope,
  PenTool,
  ShieldCheck,
  Zap,
} from "lucide-react";
import { AppShell, GenerateButton, proposalTitle, useRuns, useStartProposal } from "@/components/shell";
import { HeroOrbit } from "@/components/hero-orbit";
import { Aurora, CountUp, SectionHead, SpotlightCard } from "@/components/fx";
import type { RfpDoc, Run } from "@/lib/api";
import { useConfig, useRfp } from "@/lib/use-api";
import { AGENT_COLOR, ago, cn, hasDeck, kpiValue, residencyLabel, shortMarket, STATUS } from "@/lib/ui";

const AGENTS = [
  {
    key: "research" as const,
    icon: Microscope,
    step: "01",
    name: "Research & Analysis",
    does: "Breaks the brief into root causes and checks every claim against a real source. A claim whose quote can't be found word for word is dropped.",
  },
  {
    key: "strategy" as const,
    icon: PenTool,
    step: "02",
    name: "Strategy & Storyboarding",
    does: "Writes the one-line answer, the storyline, then two-column slides. Every number comes from the business-case calculations, never typed by the model.",
  },
  {
    key: "qa" as const,
    icon: ShieldCheck,
    step: "03",
    name: "Engagement Lead & QA",
    does: "Runs the quality gates, fact-checks every claim twice, then reviews the deck as a tough Partner and as the client's CEO. Problems go back to the agent that owns them.",
  },
];

const GUARDS = [
  { icon: BookOpenCheck, title: "Sourced, not invented", body: "Every fact carries an exact quote from its source." },
  { icon: Hash, title: "Numbers from code", body: "Calculations are done in code; a model typing a number fails the deck." },
  { icon: Gauge, title: "Honest about targets", body: "Each target is rated Realistic, Stretch or Unrealistic against evidence." },
  { icon: Lock, title: "Stays in scope", body: "Budget cap and \"no ERP/POS replacement\" are enforced, not hoped for." },
];

export default function Home() {
  const { runs } = useRuns();
  const rfp = useRfp();
  const gates = useConfig()?.gates;
  const done = (runs ?? []).filter((r) => r.status === "succeeded" || r.status === "awaiting_approval");
  const latest = done.find((r) => r.kind === "base");

  return (
    <AppShell>
      {/* Hero */}
      <section className="relative overflow-hidden border-b border-line">
        <Aurora />
        <div className="relative mx-auto grid max-w-6xl items-center gap-10 px-6 pb-14 pt-12 md:px-10 lg:grid-cols-[1.05fr_1fr] lg:pt-16">
          <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}>
            <p className="inline-flex items-center gap-2 rounded-full border border-line bg-white/[0.03] px-3 py-1 text-[11px] text-muted">
              <span className="size-1.5 rounded-full bg-pass shadow-[0_0_8px_#34d399]" /> Three AI agents · one reviewed proposal
            </p>
            <h1 className="mt-5 text-[38px] font-semibold leading-[1.05] tracking-tight md:text-[54px]">
              From client RFP to a <span className="text-gradient">board-ready proposal</span> in minutes.
            </h1>
            <p className="mt-5 max-w-xl text-[15px] leading-relaxed text-muted">
              Paste a client&apos;s RFP or brief. Three agents research it, build the business case and write a CEO-ready
              deck, checking every number. You review it and decide when it&apos;s released.
            </p>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <GenerateButton label="Start a new proposal" />
              {latest && (
                <Link
                  href={`/runs/${latest.id}`}
                  className="inline-flex items-center gap-1.5 rounded-xl px-4 py-3 text-[13px] text-muted transition hover:text-fg"
                >
                  See the latest proposal <ArrowRight className="size-3.5" />
                </Link>
              )}
            </div>
            {latest?.summary && (
              <dl className="mt-10 grid max-w-lg grid-cols-3 gap-4 border-t border-line pt-6">
                <div>
                  <dt className="text-[11px] text-faint">Quality checks</dt>
                  <dd className="mt-1 font-mono text-[22px] text-pass">
                    <CountUp value={latest.summary.gates_passed ?? 0} format={(n) => Math.round(n).toString()} />/
                    {latest.summary.gates_total}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-faint">Slides</dt>
                  <dd className="mt-1 font-mono text-[22px]">
                    <CountUp value={latest.summary.slides ?? 0} format={(n) => Math.round(n).toString()} />
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-faint">Cost per proposal</dt>
                  <dd className="mt-1 font-mono text-[22px]">~$0.15</dd>
                </div>
              </dl>
            )}
          </motion.div>
          <motion.div initial={{ opacity: 0, scale: 0.96 }} animate={{ opacity: 1, scale: 1 }} transition={{ delay: 0.15, duration: 0.9 }}>
            <HeroOrbit gates={gates?.length} />
          </motion.div>
        </div>
      </section>

      <div className="mx-auto max-w-6xl px-6 pb-24 md:px-10">
        <WhatThisIs />

        {/* The sample brief */}
        <section id="brief" className="pt-20">
          <SectionHead
            eyebrow="The sample brief"
            title="Try it on Horizon Retail Group"
            body="The case this system was built and tested on: a GCC grocer with weak forecasts, stockouts and waste. Run it, or start a new proposal from your own client's brief."
          />
          <ClientBrief rfp={rfp} />
        </section>

        {/* Proposals */}
        <section className="pt-20">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <SectionHead eyebrow="Proposals" title="Your proposals" body="Open one to read the recommendation, the slides and the review." />
          </div>
          <ProposalList runs={runs} />
        </section>

        {/* How it works */}
        <section className="pt-20">
          <SectionHead
            eyebrow="Under the hood"
            title="A consulting team of three agents"
            body="They hand work to each other in a fixed order, and the reviewer can send work back. Nothing reaches you without passing the checks."
          />
          <div className="mt-8 grid gap-4 md:grid-cols-3">
            {AGENTS.map((a, i) => (
              <motion.div
                key={a.key}
                initial={{ opacity: 0, y: 18 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true, margin: "-10% 0px" }}
                transition={{ delay: i * 0.1, duration: 0.6 }}
              >
                <SpotlightCard className="h-full p-6" color={`${AGENT_COLOR[a.key]}14`} edge={`${AGENT_COLOR[a.key]}aa`}>
                  <div className="flex items-center justify-between">
                    <span
                      className="grid size-10 place-items-center rounded-xl border"
                      style={{ borderColor: `${AGENT_COLOR[a.key]}40`, background: `${AGENT_COLOR[a.key]}12` }}
                    >
                      <a.icon className="size-5" style={{ color: AGENT_COLOR[a.key] }} />
                    </span>
                    <span className="font-mono text-[12px] text-faint">{a.step}</span>
                  </div>
                  <p className="mt-5 text-[16px] font-medium">{a.name}</p>
                  <p className="mt-2 text-[13px] leading-relaxed text-muted">{a.does}</p>
                  {a.key === "qa" && gates && (
                    <p className="mt-3 text-[11.5px] text-faint">
                      {gates.length} gates: {gates.filter((g) => g.kind === "code").length} decided by code,{" "}
                      {gates.filter((g) => g.kind !== "code").length} by AI judges.
                    </p>
                  )}
                </SpotlightCard>
              </motion.div>
            ))}
          </div>
          <div className="mt-10 grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-4">
            {GUARDS.map((g, i) => (
              <motion.div
                key={g.title}
                initial={{ opacity: 0, y: 10 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.07 }}
                className="flex gap-3"
              >
                <g.icon className="mt-0.5 size-4 shrink-0 text-brand" />
                <div>
                  <p className="text-[13px] font-medium">{g.title}</p>
                  <p className="mt-1 text-[12px] leading-relaxed text-muted">{g.body}</p>
                </div>
              </motion.div>
            ))}
          </div>
        </section>
      </div>
    </AppShell>
  );
}

const HOW = [
  {
    icon: ClipboardPaste,
    title: "Give it the brief",
    body: "Paste or upload the client's RFP, or use the sample. Check what it understood (targets, budget, constraints) and fill any gaps.",
  },
  {
    icon: Microscope,
    title: "Agents build the proposal",
    body: "Research finds root causes and sourced evidence, Strategy builds the business case and the deck, QA checks every claim and number.",
  },
  {
    icon: UserCheck,
    title: "You review and release",
    body: "Read the deck with every source one click away. Ask for changes in plain words, then approve it before it goes to the client.",
  },
];

/** The first thing a new visitor reads: what the product is for, and how to use it. */
function WhatThisIs() {
  return (
    <section className="pt-14">
      <div className="grid gap-8 lg:grid-cols-[1fr_1.6fr]">
        <div>
          <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-brand">What this is</p>
          <h2 className="mt-2 text-[24px] font-semibold leading-tight tracking-tight">A proposal team for consulting pitches</h2>
          <p className="mt-3 text-[13.5px] leading-relaxed text-muted">
            For consultants answering a client RFP. You bring the brief; three AI agents act as researcher, strategist and
            engagement lead, and hand you a CEO-ready deck where every fact has a source and every number a calculation.
          </p>
          <p className="mt-3 flex gap-2 text-[12px] leading-relaxed text-faint">
            <Info className="mt-0.5 size-3.5 shrink-0" />
            The evidence base is strongest for retail and grocery supply chains. Briefs from other industries run with a
            lower-confidence flag.
          </p>
          <div className="mt-5">
            <GenerateButton size="sm" label="Start a new proposal" />
          </div>
        </div>
        <ol className="grid gap-3 sm:grid-cols-3">
          {HOW.map((h, i) => (
            <li key={h.title} className="card relative p-5">
              <span className="font-mono text-[11px] text-faint">{String(i + 1).padStart(2, "0")}</span>
              <h.icon className="mt-3 size-5 text-brand" />
              <p className="mt-3 text-[14px] font-medium">{h.title}</p>
              <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">{h.body}</p>
              {i < HOW.length - 1 && (
                <ArrowRight className="absolute -right-2.5 top-1/2 hidden size-4 -translate-y-1/2 text-faint sm:block" />
              )}
            </li>
          ))}
        </ol>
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
    <motion.div
      initial={{ opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: "-10% 0px" }}
      transition={{ duration: 0.6 }}
      className="card mt-8 overflow-hidden"
    >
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

type Filter = "all" | "ready" | "review" | "active" | "stopped";
const FILTERS: { key: Filter; label: string; match: (r: Run) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "ready", label: "Ready", match: (r) => r.status === "succeeded" },
  { key: "review", label: "Awaiting review", match: (r) => r.status === "awaiting_approval" },
  { key: "active", label: "In progress", match: (r) => r.status === "running" || r.status === "queued" },
  { key: "stopped", label: "Failed or stopped", match: (r) => ["failed", "cancelled", "rejected"].includes(r.status) },
];

function ProposalList({ runs }: { runs: Run[] | null }) {
  const [filter, setFilter] = useState<Filter>("all");
  if (runs == null)
    return (
      <div className="mt-8 grid gap-4 md:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i} className="card h-40 animate-pulse" />
        ))}
      </div>
    );
  const counts = Object.fromEntries(FILTERS.map((f) => [f.key, runs.filter(f.match).length])) as Record<Filter, number>;
  const shown = runs.filter(FILTERS.find((f) => f.key === filter)!.match).slice(0, 6);
  const chips = runs.length > 0 && (
    <div className="mt-6 flex flex-wrap gap-1.5">
      {FILTERS.filter((f) => f.key === "all" || counts[f.key] > 0).map((f) => (
        <button
          key={f.key}
          onClick={() => setFilter(f.key)}
          className={cn(
            "rounded-full border px-2.5 py-1 text-[11.5px] transition",
            filter === f.key ? "border-line-strong bg-white/[0.07] text-fg" : "border-line text-muted hover:text-fg",
          )}
        >
          {f.label} <span className="font-mono text-faint">{counts[f.key]}</span>
        </button>
      ))}
    </div>
  );
  if (!runs.length)
    return (
      <div className="card mt-8 flex flex-col items-center gap-3 p-10 text-center">
        <FileText className="size-6 text-faint" />
        <p className="text-[14px]">No proposals yet</p>
        <p className="max-w-sm text-[13px] text-muted">Generate the first one from the brief above. It takes a few minutes.</p>
      </div>
    );
  return (
    <>
    {chips}
    <div className="mt-4 grid gap-4 md:grid-cols-2">
      {shown.map((r, i) => {
        const s = r.summary ?? {};
        const ok = s.gates_total && s.gates_passed === s.gates_total;
        return (
          <motion.div
            key={r.id}
            initial={{ opacity: 0, y: 14 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true }}
            transition={{ delay: i * 0.05 }}
          >
            <Link href={`/runs/${r.id}`} className="block h-full">
              <SpotlightCard className="group flex h-full flex-col p-5">
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="text-faint">{ago(r.created)}</span>
                  {r.kind === "revised" && (
                    <span className="rounded-full bg-strategy/10 px-2 py-0.5 text-strategy">client change</span>
                  )}
                  {r.mode === "replay" && <span className="rounded-full bg-white/5 px-2 py-0.5 text-muted">demo</span>}
                  {r.status !== "succeeded" && STATUS[r.status] && (
                    <span className={cn("flex items-center gap-1 rounded-full px-2 py-0.5", STATUS[r.status].pill)}>
                      {r.status === "running" && <span className="size-1.5 animate-pulse rounded-full bg-brand" />}
                      {STATUS[r.status].label}
                    </span>
                  )}
                  <ArrowUpRight className="ml-auto size-4 text-faint transition group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-fg" />
                </div>
                <p className="mt-3 text-[15px] font-medium leading-snug">{proposalTitle(r)}</p>
                {s.revision_note && <p className="mt-1.5 text-[12px] text-strategy">Change: {s.revision_note}</p>}
                {s.ask && <p className="mt-2 line-clamp-2 text-[13px] leading-relaxed text-muted">{s.ask}</p>}
                {hasDeck(r.status) && (
                  <div className="mt-auto flex flex-wrap gap-x-4 gap-y-1 pt-4 text-[11.5px] text-muted">
                    <span className={cn(ok ? "text-pass" : "text-warn")}>
                      {ok ? "✓ All quality checks passed" : `${s.gates_passed}/${s.gates_total} checks passed`}
                    </span>
                    {s.slides ? <span>{s.slides} slides</span> : null}
                  </div>
                )}
              </SpotlightCard>
            </Link>
          </motion.div>
        );
      })}
      {!shown.length && <p className="text-[13px] text-faint">No proposals in this view.</p>}
    </div>
    </>
  );
}
