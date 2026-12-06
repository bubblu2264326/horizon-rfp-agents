"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { LayoutGroup, motion } from "motion/react";
import { ArrowUpRight, ChevronLeft, CircleAlert, Download, FileSearch, GitBranch, GitCompareArrows } from "lucide-react";
import { toast } from "sonner";
import {
  api,
  type BusinessCase,
  type ChangeReport,
  type CritiqueRound,
  type Fact,
  type RequirementDiff,
  type RfpDoc,
  type Run,
  type Slide,
} from "@/lib/api";
import { AGENT_LABEL, useRunStream } from "@/lib/run-stream";
import { AGENT_COLOR, cn, runLabel, usd } from "@/lib/ui";
import { PipelineGraph } from "./pipeline-graph";
import { Timeline } from "./timeline";
import { Critique, GateBoard } from "./gates";
import { Overview } from "./overview";
import { BuildProgress } from "./progress";
import { SlideGrid, type DeckData } from "./slides";

type Tab = "overview" | "slides" | "quality" | "trace" | "changes" | "activity" | "cost";

interface Artefacts {
  deck: DeckData;
  critiques?: CritiqueRound[];
  change?: ChangeReport;
  diff?: RequirementDiff;
}

async function loadArtefacts(id: string, revised: boolean): Promise<Artefacts> {
  const opt = <T,>(p: Promise<T>) => p.catch(() => undefined);
  const [slides, bc, facts, rfp, critiques, change, diff] = await Promise.all([
    api.file<Slide[]>(id, "slides.json"),
    opt(api.file<BusinessCase>(id, "business_case.json")),
    opt(api.file<Record<string, Fact>>(id, "facts.json")),
    opt(api.file<RfpDoc>(id, "rfp.json")),
    opt(api.file<CritiqueRound[]>(id, "critiques.json")),
    revised ? opt(api.file<ChangeReport>(id, "change_report.json")) : undefined,
    revised ? opt(api.file<RequirementDiff>(id, "requirement_diff.json")) : undefined,
  ]);
  return { deck: { slides, bc, facts, rfp }, critiques, change, diff };
}

export function RunView({ id }: { id: string }) {
  const s = useRunStream(id);
  const [run, setRun] = useState<Run | null>(null);
  const [art, setArt] = useState<Artefacts | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [slide, setSlide] = useState<number | null>(null);
  const [budget, setBudget] = useState(1.5);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    api
      .run(id)
      .then(setRun)
      .catch((e: Error) => e.message.startsWith("404") && setMissing(true));
    api.config().then((c) => setBudget(c.budget_usd)).catch(() => {});
  }, [id, s.status]);

  // A finished run is finished as soon as the API says so; don't wait for its event log to replay.
  const finished = run?.status === "succeeded" || s.status === "succeeded";
  const failed = run?.status === "failed" || s.status === "failed";
  useEffect(() => {
    if (!finished || !run?.kind) return;
    loadArtefacts(id, run.kind === "revised")
      .then(setArt)
      .catch(() => {});
  }, [id, finished, run?.kind]);

  // Announce completion once, only for runs watched live.
  const wasLive = useRef(false);
  useEffect(() => {
    if (s.status === "running" && s.events.length < 5) wasLive.current = true;
    if (!wasLive.current) return;
    if (s.status === "succeeded") {
      toast.success("Your proposal is ready", { description: "Read the recommendation, then download the deck." });
      wasLive.current = false;
    } else if (s.status === "failed") {
      toast.error("The proposal could not be finished", { description: s.error });
      wasLive.current = false;
    }
  }, [s.status, s.events.length, s.error]);

  // Tick once a second while running so the elapsed clock moves between events.
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (s.status !== "running") return;
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [s.status]);

  const elapsed = s.started ? Math.max(0, (s.ended ?? now) - s.started) : 0;
  const isRevised = run?.kind === "revised";
  const open = (t: Tab, i?: number) => {
    setSlide(i ?? null);
    setTab(t);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const tabs: { key: Tab; label: string }[] = [
    { key: "overview", label: "Overview" },
    { key: "slides", label: "Slides" },
    { key: "quality", label: "Review" },
    { key: "trace", label: "Evidence trail" },
    ...(isRevised ? [{ key: "changes" as Tab, label: "What changed" }] : []),
    { key: "activity", label: "Activity" },
    { key: "cost", label: "Cost" },
  ];

  if (missing)
    return (
      <div className="mx-auto flex max-w-md flex-col items-center px-6 pt-28 text-center">
        <FileSearch className="size-7 text-faint" />
        <p className="mt-4 text-[18px] font-medium">Proposal not found</p>
        <p className="mt-2 text-[13px] text-muted">The link may be mistyped, or the proposal was removed.</p>
        <Link href="/" className="mt-6 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink">
          Back to proposals
        </Link>
      </div>
    );

  return (
    <div className="mx-auto max-w-[1280px] px-5 pb-24 pt-6 md:px-10 md:pt-8">
      <Link href="/" className="inline-flex items-center gap-1 text-[12px] text-faint transition hover:text-fg">
        <ChevronLeft className="size-3.5" /> All proposals
      </Link>

      {/* Header */}
      <div className="mt-4 flex flex-col gap-5 lg:flex-row lg:items-end">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
            <span className="text-faint">{runLabel(id)}</span>
            <StatusPill status={finished ? "succeeded" : failed ? "failed" : s.status} />
            {isRevised && <span className="rounded-full bg-strategy/10 px-2 py-0.5 text-strategy">client change</span>}
            {run?.mode === "replay" && (
              <span title="Replayed from a recorded run: instant and free" className="rounded-full bg-white/5 px-2 py-0.5 text-muted">
                demo
              </span>
            )}
          </div>
          <motion.h1
            key={finished ? "done" : "building"}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            className="mt-2 max-w-4xl text-[24px] font-semibold leading-tight tracking-tight md:text-[30px]"
          >
            {failed
              ? "This proposal could not be finished"
              : !finished
                ? "Building your proposal…"
                : `${isRevised ? "Updated proposal" : "Proposal"} for ${art?.deck.rfp?.client ?? "Horizon Retail Group"}`}
          </motion.h1>
          {isRevised && run?.summary?.revision_note && (
            <p className="mt-2 text-[13px] text-strategy">Change: {run.summary.revision_note}</p>
          )}
        </div>
        {art && (
          <div className="flex flex-wrap gap-2">
            <Link
              href={`/revise?from=${id}`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] px-3 py-2 text-[12.5px] transition hover:bg-white/[0.07]"
            >
              <GitBranch className="size-3.5" /> Client changed something?
            </Link>
            <a
              href={api.fileUrl(id, "trace.html")}
              target="_blank"
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] px-3 py-2 text-[12.5px] transition hover:bg-white/[0.07]"
            >
              <FileSearch className="size-3.5" /> Evidence report <ArrowUpRight className="size-3 text-faint" />
            </a>
            <a
              href={api.fileUrl(id, "deck.pptx")}
              className="inline-flex items-center gap-1.5 rounded-lg bg-fg px-3.5 py-2 text-[12.5px] font-medium text-ink transition hover:bg-white"
            >
              <Download className="size-3.5" /> Download PowerPoint
            </a>
          </div>
        )}
      </div>

      {failed && (
        <div className="mt-6 flex items-start gap-3 rounded-xl border border-fail/30 bg-fail/5 p-4 text-[13px]">
          <CircleAlert className="mt-0.5 size-4 shrink-0 text-fail" />
          <div>
            <p className="font-medium text-fail">Something went wrong while building this proposal.</p>
            <p className="mt-1 text-muted">
              {s.error?.includes("ReplayMiss")
                ? "This demo has no recorded answer for this exact request, so it stopped without spending anything. Run it for real instead."
                : "Nothing was sent anywhere. You can start a new proposal from the home page."}
            </p>
            {s.error && <p className="mt-2 font-mono text-[11.5px] text-faint">{s.error}</p>}
          </div>
        </div>
      )}

      {!finished && !failed && (
        <div className="mt-8">
          <BuildProgress s={s} elapsed={elapsed} />
        </div>
      )}

      {finished && (
        <>
          <LayoutGroup>
            <div className="mt-8 flex gap-1 overflow-x-auto border-b border-line [scrollbar-width:none]">
              {tabs.map((t) => (
                <button
                  key={t.key}
                  onClick={() => open(t.key)}
                  className={cn(
                    "relative shrink-0 px-3.5 pb-2.5 pt-1 text-[13px] transition-colors",
                    tab === t.key ? "text-fg" : "text-muted hover:text-fg",
                  )}
                >
                  {t.label}
                  {tab === t.key && <motion.span layoutId="tab-underline" className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-brand" />}
                </button>
              ))}
            </div>
          </LayoutGroup>

          <motion.div
            key={tab}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.25 }}
            className="mt-6"
          >
            {!art && <div className="card h-64 animate-pulse" />}
            {art && tab === "overview" && (
              <Overview run={run} deck={art.deck} s={s} critiques={art.critiques} change={art.change} diff={art.diff} onOpen={open} />
            )}
            {art && tab === "slides" && (
              <>
                <TabIntro>Click a slide to enlarge it and see where each number comes from. Use the arrow keys to move between slides.</TabIntro>
                <SlideGrid key={slide ?? -1} deck={art.deck} initial={slide} />
              </>
            )}
            {tab === "quality" && <QualityTab s={s} critiques={art?.critiques} />}
            {art && tab === "trace" && <TraceTab deck={art.deck} id={id} />}
            {art && tab === "changes" && <ChangesTab art={art} />}
            {tab === "activity" && <LiveTab s={s} />}
            {tab === "cost" && <CostTab s={s} budget={budget} />}
          </motion.div>
        </>
      )}
    </div>
  );
}

function TabIntro({ children }: { children: React.ReactNode }) {
  return <p className="mb-5 max-w-3xl text-[13px] leading-relaxed text-muted">{children}</p>;
}

function StatusPill({ status }: { status: string }) {
  const map: Record<string, [string, string]> = {
    connecting: ["bg-white/5 text-muted", "loading"],
    queued: ["bg-white/5 text-muted", "queued"],
    running: ["bg-brand/15 text-brand", "in progress"],
    succeeded: ["bg-pass/10 text-pass", "ready"],
    failed: ["bg-fail/10 text-fail", "failed"],
  };
  const [cls, label] = map[status] ?? map.connecting;
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 font-medium", cls)}>
      {status === "running" && <span className="size-1.5 animate-pulse rounded-full bg-brand" />}
      {label}
    </span>
  );
}

function LiveTab({ s }: { s: ReturnType<typeof useRunStream> }) {
  return (
    <div className="space-y-6">
      <TabIntro>
        For the technically curious: how the three agents handed work to each other, every step they took and every AI call they
        made, in order.
      </TabIntro>
      <div className="card overflow-hidden p-2">
        <PipelineGraph nodes={s.nodes} active={s.active} />
      </div>
      <section className="card p-4">
        <Timeline events={s.events} />
      </section>
    </div>
  );
}

function QualityTab({ s, critiques }: { s: ReturnType<typeof useRunStream>; critiques?: CritiqueRound[] }) {
  const last = critiques?.[critiques.length - 1];
  return (
    <div className="space-y-6">
      <TabIntro>
        Before you see a deck, it goes through automatic checks (sources match, numbers come from the calculations, the budget is
        respected) and two reviews: a Partner and the client&apos;s CEO. Anything that fails goes back to the agent that owns it.
      </TabIntro>
      <section className="card p-4">
        <p className="mb-3 text-[11px] uppercase tracking-[0.08em] text-faint">Quality checks by review round · click one for details</p>
        <GateBoard rounds={s.gates} />
      </section>
      {last && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Critique persona="partner" data={last.partner} />
          <Critique persona="ceo" data={last.ceo} />
        </div>
      )}
      {s.gates.length > 1 && (
        <section className="card p-4 text-[13px] text-muted">
          Critique loop: {s.gates.map((r) => `${r.gates.filter((g) => g.passed).length}/${r.gates.length}`).join(" → ")} gates passing
          across {s.gates.length} rounds. Anything still open after the cap is disclosed in the deck notes and the trace,
          not looped forever.
        </section>
      )}
    </div>
  );
}

function TraceTab({ deck, id }: { deck: DeckData; id: string }) {
  const reqs: { id: string; text: string; category: string }[] = deck.rfp?.requirements ?? [];
  const [hover, setHover] = useState<string | null>(null);
  return (
    <div>
    <TabIntro>
      Every requirement in the client&apos;s brief, and the slides that answer it. A highlighted square means that slide covers the
      requirement. The{" "}
      <a href={api.fileUrl(id, "trace.html")} target="_blank" className="text-fg underline decoration-line-strong underline-offset-2">
        evidence report
      </a>{" "}
      goes one level deeper: the source quote behind every claim and the calculation behind every number.
    </TabIntro>
    <div className="card overflow-x-auto p-4">
      <p className="mb-3 text-[11px] uppercase tracking-[0.08em] text-faint">Requirement → slide coverage</p>
      <table className="text-[11px]">
        <thead>
          <tr>
            <th className="w-[360px]" />
            {deck.slides.map((s) => (
              <th key={s.id} className={cn("w-9 pb-2 font-mono font-normal text-faint", hover === s.id && "text-fg")}>
                {s.id.replace("S", "")}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {reqs.map((r, ri) => {
            const covered = deck.slides.filter((s) => s.requirement_ids.includes(r.id)).length;
            return (
              <tr key={r.id} className="group">
                <td className="py-1 pr-4">
                  <span className="mr-2 font-mono text-faint">{r.id}</span>
                  <span className={covered ? "text-fg/85" : "text-fail"}>{r.text.slice(0, 64)}{r.text.length > 64 ? "…" : ""}</span>
                </td>
                {deck.slides.map((s, si) => {
                  const on = s.requirement_ids.includes(r.id);
                  return (
                    <td key={s.id} className="text-center" onMouseEnter={() => setHover(s.id)} onMouseLeave={() => setHover(null)}>
                      <motion.span
                        initial={{ scale: 0 }}
                        animate={{ scale: 1 }}
                        transition={{ delay: (ri + si) * 0.006 }}
                        className={cn(
                          "inline-block size-3 rounded-[3px]",
                          on ? "bg-brand shadow-[0_0_10px_-2px_#f0663a]" : "bg-white/[0.04] group-hover:bg-white/[0.07]",
                        )}
                      />
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-4 text-[12px] text-muted">Every requirement is answered by at least one slide; a requirement with none would fail the review.</p>
    </div>
    </div>
  );
}

function CostTab({ s, budget }: { s: ReturnType<typeof useRunStream>; budget: number }) {
  const byAgent = useMemo(() => {
    const m: Record<string, { calls: number; usd: number; inTok: number; outTok: number; latency: number; saved: number }> = {};
    for (const c of s.calls) {
      const k = c.agent === "intake" ? "system" : c.agent;
      m[k] ??= { calls: 0, usd: 0, inTok: 0, outTok: 0, latency: 0, saved: 0 };
      m[k].calls++;
      m[k].usd += c.usd;
      m[k].inTok += c.input_tokens;
      m[k].outTok += c.output_tokens;
      m[k].latency += c.latency_s;
      m[k].saved += c.saved_usd ?? 0;
    }
    return m;
  }, [s.calls]);
  const perRun = s.usd > 0 ? s.usd : Object.values(byAgent).reduce((a, b) => a + b.saved, 0);
  const max = Math.max(...Object.values(byAgent).map((a) => a.inTok + a.outTok), 1);
  return (
    <div className="grid gap-6 lg:grid-cols-[1.2fr_1fr]">
      <section className="card p-5">
        <p className="mb-4 text-[11px] uppercase tracking-[0.08em] text-faint">Tokens and spend by agent</p>
        <div className="space-y-4">
          {Object.entries(byAgent).map(([k, a], i) => (
            <div key={k}>
              <div className="flex items-baseline justify-between text-[12px]">
                <span className="flex items-center gap-2">
                  <span className="size-2 rounded-full" style={{ background: AGENT_COLOR[k as keyof typeof AGENT_COLOR] }} />
                  {AGENT_LABEL[k as keyof typeof AGENT_LABEL] ?? k}
                </span>
                <span className="font-mono text-muted">
                  {a.calls} calls · {((a.inTok + a.outTok) / 1000).toFixed(0)}k tok · {usd(a.usd || a.saved, 4)}
                </span>
              </div>
              <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-white/5">
                <motion.div
                  initial={{ width: 0 }}
                  animate={{ width: `${((a.inTok + a.outTok) / max) * 100}%` }}
                  transition={{ delay: i * 0.08, type: "spring", stiffness: 80, damping: 18 }}
                  className="h-full rounded-full"
                  style={{ background: AGENT_COLOR[k as keyof typeof AGENT_COLOR] }}
                />
              </div>
            </div>
          ))}
        </div>
      </section>
      <section className="card p-5">
        <p className="mb-4 text-[11px] uppercase tracking-[0.08em] text-faint">Unit economics</p>
        <dl className="space-y-3 text-[13px]">
          <Row k="Cost of one full run" v={usd(perRun, 3)} />
          <Row k="Run budget (hard stop)" v={`$${budget.toFixed(2)}`} />
          <Row k="100 proposals / month" v={usd(perRun * 100, 2)} />
          <Row k="Re-run from cache (demo, CI, audit)" v="$0.000" />
        </dl>
        <p className="mt-5 text-[12px] leading-relaxed text-muted">
          Writers run on a low-cost model; the judges run on a different model family to avoid self-preference. Every call is
          recorded, so tests and demos replay deterministically at zero cost, and a budget guard stops a run before it overspends.
        </p>
      </section>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex items-baseline justify-between border-b border-line pb-2">
      <dt className="text-muted">{k}</dt>
      <dd className="font-mono text-fg">{v}</dd>
    </div>
  );
}

function ChangesTab({ art }: { art: Artefacts }) {
  const c = art.change;
  const byId = Object.fromEntries(art.deck.slides.map((s) => [s.id, s]));
  return (
    <div className="space-y-6">
      {art.diff && (
        <section className="card p-5">
          <p className="mb-2 flex items-center gap-2 text-[11px] uppercase tracking-[0.08em] text-faint">
            <GitCompareArrows className="size-3.5 text-strategy" /> Requirement change applied
          </p>
          <p className="text-[15px]">{art.diff.summary}</p>
          <DiffList diff={art.diff} />
        </section>
      )}
      {c && (
        <section className="card p-5">
          <div className="flex flex-wrap gap-6 text-[13px]">
            <span><b className="font-mono text-warn">{c.changed.length}</b> <span className="text-muted">slides changed</span></span>
            <span><b className="font-mono text-muted">{c.unchanged.length}</b> <span className="text-muted">unchanged</span></span>
            <span><b className="font-mono text-pass">{c.added.length}</b> <span className="text-muted">added</span></span>
            <span><b className="font-mono text-fail">{c.removed.length}</b> <span className="text-muted">removed</span></span>
          </div>
          <div className="mt-4 space-y-2">
            {c.changed.map((x, i) => (
              <motion.div
                key={x.id}
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.04 }}
                className="rounded-lg border border-line bg-black/20 p-3 text-[13px]"
              >
                <span className="mr-2 font-mono text-[11px] text-faint">{x.id}</span>
                {x.old_title !== x.new_title ? (
                  <>
                    <span className="text-fail/80 line-through decoration-fail/50">{x.old_title}</span>
                    <span className="mx-2 text-faint">→</span>
                    <span className="text-pass">{x.new_title}</span>
                  </>
                ) : (
                  <span className="text-fg/85">{x.new_title} <span className="text-faint">(body revised)</span></span>
                )}
                {byId[x.id]?.takeaway && <p className="mt-1 pl-9 text-[12px] text-muted">{byId[x.id].takeaway}</p>}
              </motion.div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

export function DiffList({ diff }: { diff: RequirementDiff }) {
  const items: { label: string; text: string }[] = [
    ...(diff.constraint_changes ?? []).map((c) => ({ label: c.id ? `Rule ${c.id} updated` : "New rule", text: c.text })),
    ...(diff.kpi_changes ?? []).map((k) => ({ label: `Target ${k.id} updated`, text: `${k.field.replace(/_/g, " ")} → ${String(k.new_value)}` })),
    ...(diff.requirement_changes ?? []).map((r) => ({
      label: { add: "New requirement", remove: "Requirement removed", edit: "Requirement edited" }[r.op] ?? r.op,
      text: r.text ?? r.id,
    })),
    ...Object.entries(diff.deck_changes ?? {}).map(([k, v]) => ({ label: "Deck format", text: `${k.replace(/_/g, " ")}: ${String(v)}` })),
  ];
  return (
    <ul className="mt-3 space-y-1.5">
      {items.map((it, i) => (
        <li key={i} className="flex gap-3 text-[13px]">
          <span className="shrink-0 rounded bg-strategy/10 px-1.5 py-0.5 text-[11px] text-strategy">{it.label}</span>
          <span className="text-fg/85">{it.text}</span>
        </li>
      ))}
      {(diff.out_of_scope ?? []).map((o: string, i: number) => (
        <li key={`o${i}`} className="flex gap-3 text-[13px]">
          <span className="shrink-0 rounded bg-fail/10 px-1.5 py-0.5 text-[11px] text-fail">Not applied: out of scope</span>
          <span className="text-fg/85">{o}</span>
        </li>
      ))}
    </ul>
  );
}
