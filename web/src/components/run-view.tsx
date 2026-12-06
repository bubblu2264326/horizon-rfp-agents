"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { ArrowUpRight, CircleAlert, Download, FileCode2, GitCompareArrows, Sparkles } from "lucide-react";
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
import { AGENT_COLOR, cn, runLabel, secs, usd } from "@/lib/ui";
import { PipelineGraph } from "./pipeline-graph";
import { Timeline } from "./timeline";
import { Critique, GateBoard } from "./gates";
import { AnimatedNumber, BudgetBar, Stat } from "./metrics";
import { SlideGrid, type DeckData } from "./slides";

type Tab = "live" | "deck" | "quality" | "trace" | "cost" | "changes";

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
  const [tab, setTab] = useState<Tab>("live");
  const [budget, setBudget] = useState(1.5);

  useEffect(() => {
    api.run(id).then(setRun).catch(() => {});
    api.config().then((c) => setBudget(c.budget_usd)).catch(() => {});
  }, [id, s.status]);

  useEffect(() => {
    if (s.status !== "succeeded" || !run?.kind) return;
    loadArtefacts(id, run.kind === "revised")
      .then(setArt)
      .catch(() => {});
  }, [id, s.status, run?.kind]);

  // Announce completion once, only for runs watched live.
  const wasLive = useRef(false);
  useEffect(() => {
    if (s.status === "running" && s.events.length < 5) wasLive.current = true;
    if (!wasLive.current) return;
    if (s.status === "succeeded") {
      toast.success("Deck ready", { description: "Gates, critiques and the trace are in." });
      wasLive.current = false;
    } else if (s.status === "failed") {
      toast.error("Run failed", { description: s.error });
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

  const last = s.gates[s.gates.length - 1];
  const passed = last ? last.gates.filter((g) => g.passed).length : 0;
  const elapsed = s.started ? Math.max(0, (s.ended ?? now) - s.started) : 0;
  const saved = useMemo(() => s.calls.reduce((a, c) => a + (c.saved_usd ?? 0), 0), [s.calls]);
  const isRevised = run?.kind === "revised";

  const tabs: { key: Tab; label: string; ready: boolean }[] = [
    { key: "live", label: "Live", ready: true },
    { key: "deck", label: "Deck", ready: !!art },
    { key: "quality", label: "Quality", ready: s.gates.length > 0 },
    { key: "trace", label: "Traceability", ready: !!art },
    { key: "cost", label: "Cost", ready: s.calls.length > 0 },
    ...(isRevised ? [{ key: "changes" as Tab, label: "Changes", ready: !!art }] : []),
  ];

  return (
    <div className="mx-auto max-w-[1400px] px-6 pb-24 pt-8 md:px-10">
      {/* Header */}
      <div className="flex flex-wrap items-end gap-4">
        <div>
          <p className="flex items-center gap-2 font-mono text-[11px] text-faint">
            <span>{id}</span>
            {run?.baseline && (
              <span className="rounded bg-strategy/10 px-1.5 text-strategy">revision of {runLabel(run.baseline)}</span>
            )}
          </p>
          <h1 className="mt-1 flex items-center gap-3 text-2xl font-semibold tracking-tight">
            {isRevised ? "Revised proposal" : "Proposal run"}
            <StatusPill status={s.status} />
            {run?.mode && (
              <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[11px] font-normal text-muted">
                {run.mode}
              </span>
            )}
          </h1>
        </div>
        <div className="ml-auto flex gap-2">
          {art && (
            <>
              <a
                href={api.fileUrl(id, "trace.html")}
                target="_blank"
                className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] px-3 py-1.5 text-[12px] hover:bg-white/[0.07]"
              >
                <FileCode2 className="size-3.5" /> Trace <ArrowUpRight className="size-3 text-faint" />
              </a>
              <a
                href={api.fileUrl(id, "deck.pptx")}
                className="inline-flex items-center gap-1.5 rounded-lg bg-fg px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-white"
              >
                <Download className="size-3.5" /> deck.pptx
              </a>
            </>
          )}
        </div>
      </div>

      {/* KPIs */}
      <div className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Elapsed" hint={s.active ? `in ${s.active.replace("_", " ")}` : s.status === "running" ? "between steps" : "wall clock"}>
          {secs(elapsed)}
        </Stat>
        <Stat label="Model calls" hint={`${s.calls.filter((c) => c.cache_hit).length} from cache`}>
          <AnimatedNumber value={s.calls.length} format={(n) => Math.round(n).toString()} />
        </Stat>
        <Stat label="Spend" hint={saved > 0 ? `${usd(saved, 3)} saved by replay cache` : `of $${budget} run budget`}>
          <AnimatedNumber value={s.usd} format={(n) => `$${n.toFixed(4)}`} />
          <BudgetBar spent={s.usd} budget={budget} />
        </Stat>
        <Stat label="Gates" hint={last ? `round ${last.round}` : "not yet run"}>
          {last ? (
            <span className={passed === last.gates.length ? "text-pass" : "text-fg"}>
              {passed}/{last.gates.length}
            </span>
          ) : (
            "–"
          )}
        </Stat>
        <Stat label="Tokens" hint="input → output (live calls)">
          <span className="text-base">
            {(s.tokens.input / 1000).toFixed(0)}k → {(s.tokens.output / 1000).toFixed(0)}k
          </span>
        </Stat>
      </div>

      {s.error && (
        <div className="mt-4 flex items-start gap-2 rounded-lg border border-fail/30 bg-fail/5 p-3 text-[13px] text-fail">
          <CircleAlert className="mt-0.5 size-4 shrink-0" /> {s.error}
        </div>
      )}

      {/* Tabs */}
      <LayoutGroup>
        <div className="mt-8 flex gap-1 border-b border-line">
          {tabs.map((t) => (
            <button
              key={t.key}
              disabled={!t.ready}
              onClick={() => setTab(t.key)}
              className={cn(
                "relative px-3.5 pb-2.5 pt-1 text-[13px] transition-colors disabled:cursor-not-allowed disabled:opacity-35",
                tab === t.key ? "text-fg" : "text-muted hover:text-fg",
              )}
            >
              {t.label}
              {tab === t.key && (
                <motion.span layoutId="tab-underline" className="absolute inset-x-2 -bottom-px h-px bg-brand" />
              )}
            </button>
          ))}
        </div>
      </LayoutGroup>

        <motion.div
          key={tab}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="mt-6"
        >
          {tab === "live" && <LiveTab s={s} />}
          {tab === "deck" && art && <SlideGrid deck={art.deck} />}
          {tab === "quality" && <QualityTab s={s} critiques={art?.critiques} />}
          {tab === "trace" && art && <TraceTab deck={art.deck} />}
          {tab === "cost" && <CostTab s={s} budget={budget} />}
          {tab === "changes" && art && <ChangesTab art={art} />}
        </motion.div>
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const map: Record<string, string> = {
    connecting: "bg-white/5 text-muted",
    queued: "bg-white/5 text-muted",
    running: "bg-brand/15 text-brand",
    succeeded: "bg-pass/10 text-pass",
    failed: "bg-fail/10 text-fail",
  };
  return (
    <motion.span
      key={status}
      initial={{ scale: 0.85, opacity: 0 }}
      animate={{ scale: 1, opacity: 1 }}
      className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium", map[status])}
    >
      {status === "running" && <span className="size-1.5 animate-pulse rounded-full bg-brand" />}
      {status}
    </motion.span>
  );
}

function LiveTab({ s }: { s: ReturnType<typeof useRunStream> }) {
  return (
    <div className="space-y-6">
      <div className="card overflow-hidden p-2">
        <PipelineGraph nodes={s.nodes} active={s.active} />
      </div>
      <div className="grid gap-6 lg:grid-cols-[1.25fr_1fr]">
        <section className="card p-4">
          <p className="mb-3 text-[11px] uppercase tracking-[0.08em] text-faint">Agent timeline</p>
          <Timeline events={s.events} />
        </section>
        <div className="space-y-6">
          <section className="card p-4">
            <p className="mb-3 flex items-center gap-2 text-[11px] uppercase tracking-[0.08em] text-faint">
              <Sparkles className="size-3.5 text-strategy" /> Storyline
            </p>
            {s.storyline ? (
              <>
                <p className="text-[14px] leading-relaxed text-fg">{s.storyline.governing_thought}</p>
                <ol className="mt-4 space-y-1">
                  <AnimatePresence initial={false}>
                    {(s.draft ?? s.storyline.slides).map((sl, i) => (
                      <motion.li
                        key={sl.id + (s.draft ? "-d" : "")}
                        initial={{ opacity: 0, x: -6 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{ delay: i * 0.03 }}
                        className="flex gap-3 text-[12px]"
                      >
                        <span className="w-7 shrink-0 font-mono text-faint">{sl.id}</span>
                        <span className="text-muted">{sl.title}</span>
                      </motion.li>
                    ))}
                  </AnimatePresence>
                </ol>
              </>
            ) : (
              <p className="text-[13px] text-muted">The storyline appears once Strategy drafts the ghost deck.</p>
            )}
          </section>
          {s.verdicts.length > 0 && (
            <section className="card p-4">
              <p className="mb-2 text-[11px] uppercase tracking-[0.08em] text-faint">Storyline review (before writing)</p>
              {s.verdicts.map((v, i) => (
                <div key={i} className="flex items-center gap-2 py-1 text-[12px]">
                  <span className="font-mono text-faint">#{i + 1}</span>
                  <span className={v.verdict === "PASS" ? "text-pass" : "text-warn"}>{v.verdict}</span>
                  <span className="truncate text-muted">{v.issues[0]?.problem ?? "no issues"}</span>
                </div>
              ))}
            </section>
          )}
        </div>
      </div>
    </div>
  );
}

function QualityTab({ s, critiques }: { s: ReturnType<typeof useRunStream>; critiques?: CritiqueRound[] }) {
  const last = critiques?.[critiques.length - 1];
  return (
    <div className="space-y-6">
      <section className="card p-4">
        <p className="mb-3 text-[11px] uppercase tracking-[0.08em] text-faint">Quality gates by round · click a gate for details</p>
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

function TraceTab({ deck }: { deck: DeckData }) {
  const reqs: { id: string; text: string; category: string }[] = deck.rfp?.requirements ?? [];
  const [hover, setHover] = useState<string | null>(null);
  return (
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
      <p className="mt-4 text-[12px] text-muted">
        Every requirement maps to at least one slide (gate G2). Open the trace for the evidence quote behind each claim and the
        provenance of every number.
      </p>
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
    ...(diff.constraint_changes ?? []).map((c) => ({ label: c.id ?? "new constraint", text: c.text })),
    ...(diff.kpi_changes ?? []).map((k) => ({ label: k.id, text: `${k.field} → ${JSON.stringify(k.new_value)}` })),
    ...(diff.requirement_changes ?? []).map((r) => ({ label: `${r.op} ${r.id}`, text: r.text ?? "" })),
    ...Object.entries(diff.deck_changes ?? {}).map(([k, v]) => ({ label: "deck", text: `${k}: ${JSON.stringify(v)}` })),
  ];
  return (
    <ul className="mt-3 space-y-1.5">
      {items.map((it, i) => (
        <li key={i} className="flex gap-3 text-[13px]">
          <span className="shrink-0 rounded bg-strategy/10 px-1.5 py-0.5 font-mono text-[11px] text-strategy">{it.label}</span>
          <span className="text-fg/85">{it.text}</span>
        </li>
      ))}
      {(diff.out_of_scope ?? []).map((o: string, i: number) => (
        <li key={`o${i}`} className="flex gap-3 text-[13px]">
          <span className="shrink-0 rounded bg-fail/10 px-1.5 py-0.5 font-mono text-[11px] text-fail">out of scope</span>
          <span className="text-fg/85">{o}</span>
        </li>
      ))}
    </ul>
  );
}
