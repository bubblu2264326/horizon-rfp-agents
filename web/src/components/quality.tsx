"use client";

import { useState } from "react";
import { motion } from "motion/react";
import {
  Check,
  ChevronDown,
  Crown,
  Eraser,
  Gavel,
  ListChecks,
  Repeat,
  Scale,
  ShieldCheck,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import type {
  CriticRound,
  Gate,
  GateInfo,
  Manifest,
  QualityReport,
  RoundScore,
  StorylineCandidate,
  SupportRound,
  Tiebreak,
} from "@/lib/api";
import { cn } from "@/lib/ui";

/* ------------------------------------------------------------------ plain-English labels */

export const STOP_COPY: Record<string, { short: string; long: string; tone: "pass" | "warn" }> = {
  clean: { short: "every check passed", long: "Stopped because every check passed and no reviewer had anything left to fix.", tone: "pass" },
  plateau: {
    short: "no further improvement",
    long: "Stopped because more rounds were no longer improving the deck. Pushing on risks writing for the reviewers instead of the client.",
    tone: "warn",
  },
  cap: { short: "round limit reached", long: "Stopped at the round limit. Anything still open is disclosed in the speaker notes.", tone: "warn" },
};

const MANDATE: Record<string, string> = {
  "lead-with-recommendation": "Leads with the recommendation",
  "lead-with-verdict": "Leads with the honest verdict on the targets",
  "lead-with-value": "Leads with the value at stake",
};
const mandate = (m: string) => MANDATE[m] ?? m.replace(/-/g, " ").replace(/^\w/, (c) => c.toUpperCase());

export const CRITIC: Record<string, { name: string; method: string }> = {
  pyramid: { name: "Pyramid", method: "Minto: answer first, ideas grouped and ordered" },
  storyboard: { name: "Storyboard tests", method: "Swap, proportion, paragraph, scale and fear tests" },
  strategy_kernel: { name: "Strategy kernel", method: "Rumelt: diagnosis, guiding policy, coherent actions" },
  chart_craft: { name: "Chart craft", method: "Zelazny: the right chart for the comparison" },
  story: { name: "Story", method: "Duarte: what is versus what could be; the client is the hero" },
  domain: { name: "Supply-chain domain", method: "Bullwhip, forecast-accuracy metrics, S&OP cadence" },
  procurement: { name: "Procurement", method: "Every requirement and hard constraint answered" },
};

const SCORE_PARTS = ["blocking fails", "serious issues", "failed checks", "critic findings"] as const;
const scoreTotal = (s: RoundScore) => s.reduce((a, b) => a + b, 0);

function candidates(q: QualityReport) {
  const list = q.ghost_candidates.filter((c): c is StorylineCandidate => "mandate" in c);
  const tie = q.ghost_candidates.find((c): c is { tiebreak: Tiebreak } => "tiebreak" in c)?.tiebreak;
  return { list, tie };
}

function removedClaims(q: QualityReport) {
  return q.support.flatMap((r) => r.removed.filter((a) => a.action === "removed").map((a) => ({ ...a, round: r.round })));
}

/** The method critics of the shipped round, grouped by critic. */
function criticsOf(q: QualityReport): CriticRound[] {
  const round = q.kept_round || Math.max(0, ...q.method_critics.map((m) => m.round));
  return q.method_critics.filter((m) => m.round === round);
}

/* ------------------------------------------------------------------ trust summary (overview + review tab) */

/** Four short facts a partner can read in ten seconds: why this deck can be trusted. */
export function TrustSummary({ q, manifest, onOpen }: { q: QualityReport; manifest?: Manifest | null; onOpen?: () => void }) {
  const { list } = candidates(q);
  const rounds = q.score_history.length;
  const stop = STOP_COPY[q.stop_reason] ?? STOP_COPY.cap;
  const removed = removedClaims(q).length;
  const checked = q.support.reduce((a, r) => a + Object.keys(r.votes).length, 0);
  const critics = criticsOf(q);
  const findings = critics.reduce((a, c) => a + c.failed.length, 0);
  const stability = manifest?.stability;
  const items = [
    {
      icon: Repeat,
      title: `${rounds} review round${rounds === 1 ? "" : "s"}`,
      body: `Stopped: ${stop.short}.`,
      tone: stop.tone,
    },
    list.length > 1 && {
      icon: Crown,
      title: `Best of ${list.length} storylines`,
      body: `${mandate(list.find((c) => c.chosen)?.mandate ?? "")} won on the critics' scores.`,
      tone: "pass" as const,
    },
    {
      icon: Eraser,
      title: removed ? `${removed} claim${removed === 1 ? "" : "s"} removed` : "No claim removed",
      body: removed
        ? `Two independent fact-checkers both found no support for ${removed === 1 ? "it" : "them"}.`
        : `${checked} factual claim${checked === 1 ? "" : "s"} checked against their sources by two fact-checkers.`,
      tone: "pass" as const,
    },
    {
      icon: ListChecks,
      title: findings ? `${findings} critic finding${findings === 1 ? "" : "s"}` : `${critics.length} method critics clean`,
      body: findings ? "Disclosed below; none blocks the deck on its own." : "Pyramid, storyboard, strategy, charts, story, domain, procurement.",
      tone: findings ? ("warn" as const) : ("pass" as const),
    },
    stability && {
      icon: Scale,
      title: `${Math.round(stability.score * 100)}% consistent`,
      body: `Across ${stability.runs} repeated runs of the same brief.`,
      tone: stability.score >= 0.8 ? ("pass" as const) : ("warn" as const),
    },
  ].filter(Boolean) as { icon: typeof Repeat; title: string; body: string; tone: "pass" | "warn" }[];

  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {items.slice(0, stability ? 5 : 4).map((it, i) => (
        <motion.button
          key={it.title}
          type="button"
          onClick={onOpen}
          disabled={!onOpen}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: i * 0.05 }}
          className={cn("card flex gap-3 p-4 text-left", onOpen && "transition hover:bg-white/[0.03]")}
        >
          <it.icon className={cn("mt-0.5 size-4 shrink-0", it.tone === "pass" ? "text-pass" : "text-warn")} />
          <span className="min-w-0">
            <span className="block text-[13.5px] font-medium">{it.title}</span>
            <span className="mt-0.5 block text-[12px] leading-snug text-muted">{it.body}</span>
          </span>
        </motion.button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ the full quality panel */

export function QualityPanel({
  q,
  manifest,
  gates,
  verdicts,
}: {
  q: QualityReport;
  manifest?: Manifest | null;
  gates?: Gate[][];
  /** Partner verdicts on the storyline, from the run stream. */
  verdicts?: { verdict: string }[];
}) {
  return (
    <div className="space-y-6">
      <TrustSummary q={q} manifest={manifest} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Rounds q={q} />
        <Storylines q={q} />
      </div>
      <Debate q={q} verdicts={verdicts} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Critics q={q} gates={gates} />
        <Support q={q} />
      </div>
      <Panel q={q} manifest={manifest} />
    </div>
  );
}

function SectionTitle({ icon: Icon, children, sub }: { icon: typeof Repeat; children: React.ReactNode; sub?: string }) {
  return (
    <>
      <p className="flex items-center gap-2 text-[15px] font-medium">
        <Icon className="size-4 text-qa" /> {children}
      </p>
      {sub && <p className="mt-1 text-[12.5px] leading-relaxed text-muted">{sub}</p>}
    </>
  );
}

function Rounds({ q }: { q: QualityReport }) {
  const stop = STOP_COPY[q.stop_reason] ?? STOP_COPY.cap;
  const max = Math.max(1, ...q.score_history.map(scoreTotal));
  return (
    <section className="card min-w-0 p-5">
      <SectionTitle icon={Repeat} sub="Each round: fact-check, automatic checks, reviewer panel, method critics. Fewer problems is better.">
        Review rounds
      </SectionTitle>
      <ol className="mt-4 space-y-2.5">
        {q.score_history.map((s, i) => {
          const r = i + 1;
          const total = scoreTotal(s);
          const kept = r === q.kept_round;
          return (
            <li key={r} className="text-[12.5px]">
              <div className="flex items-baseline justify-between gap-3">
                <span className={kept ? "text-fg" : "text-muted"}>
                  Round {r}
                  {kept && <span className="ml-2 rounded bg-pass/10 px-1.5 py-0.5 text-[10.5px] text-pass">shipped</span>}
                </span>
                <span className={cn("font-mono", total ? "text-warn" : "text-pass")}>
                  {total ? `${total} problem${total === 1 ? "" : "s"}` : "clean"}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                <motion.div
                  initial={{ width: 0 }}
                  animate={{ width: total ? `${(total / max) * 100}%` : "100%" }}
                  transition={{ delay: i * 0.08, type: "spring", stiffness: 70, damping: 18 }}
                  className={cn("h-full rounded-full", total ? "bg-warn/70" : "bg-pass/60")}
                />
              </div>
              {total > 0 && (
                <p className="mt-1 text-[11px] text-faint">
                  {s
                    .map((n, k) => (n ? `${n} ${SCORE_PARTS[k]}` : null))
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              )}
            </li>
          );
        })}
      </ol>
      <p className={cn("mt-4 border-t border-line pt-3 text-[12.5px]", stop.tone === "pass" ? "text-pass" : "text-warn")}>{stop.long}</p>
      {q.kept_round && q.kept_round !== q.score_history.length && (
        <p className="mt-1 text-[12px] text-muted">
          Later rounds did not beat it, so the round-{q.kept_round} deck is the one shipped.
        </p>
      )}
    </section>
  );
}

function Storylines({ q }: { q: QualityReport }) {
  const { list, tie } = candidates(q);
  if (list.length < 2)
    return (
      <section className="card min-w-0 p-5">
        <SectionTitle icon={Crown}>Storyline</SectionTitle>
        <p className="mt-2 text-[12.5px] text-muted">One storyline was drafted for this proposal (no competition between drafts).</p>
      </section>
    );
  return (
    <section className="card min-w-0 p-5">
      <SectionTitle
        icon={Crown}
        sub={`${list.length} storylines were drafted, each opening differently, and scored by the critics on titles alone.`}
      >
        Best of {list.length} storylines
      </SectionTitle>
      <ul className="mt-4 space-y-2">
        {list.map((c) => {
          const failed = Object.values(c.failed).flat().length;
          return (
            <li
              key={c.mandate}
              className={cn(
                "flex items-start gap-3 rounded-lg border p-3 text-[12.5px]",
                c.chosen ? "border-pass/30 bg-pass/[0.05]" : "border-line",
              )}
            >
              {c.chosen ? <Crown className="mt-0.5 size-3.5 shrink-0 text-pass" /> : <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-white/20" />}
              <span className="min-w-0 flex-1">
                <span className={c.chosen ? "text-fg" : "text-muted"}>{mandate(c.mandate)}</span>
                <span className="block text-[11px] text-faint">
                  {c.score[0]} serious · {failed} failed item{failed === 1 ? "" : "s"}
                  {failed > 0 && `: ${Object.entries(c.failed).map(([k, v]) => `${CRITIC[k]?.name ?? k} ${v.join(", ")}`).join("; ")}`}
                </span>
              </span>
              {c.chosen && <span className="shrink-0 text-[11px] text-pass">chosen</span>}
            </li>
          );
        })}
      </ul>
      <p className="mt-3 text-[12px] leading-relaxed text-muted">{whyChosen(list, tie)}</p>
    </section>
  );
}

function whyChosen(list: StorylineCandidate[], tie?: Tiebreak) {
  const win = list.find((c) => c.chosen);
  if (!win) return "";
  if (!tie) return `${mandate(win.mandate)} had the fewest problems.`;
  if (tie.winner === "tie")
    return `The top two scored the same. A head-to-head by the judge panel gave no consistent winner (verdicts flipped when the order was swapped${
      tie.inconsistent ? `, ${tie.inconsistent} of ${tie.consistent + tie.inconsistent} judges` : ""
    }), so the first-ranked draft was kept.`;
  return `The top two scored the same; the judge panel preferred this one in both reading orders (${tie.consistent} consistent vote${
    tie.consistent === 1 ? "" : "s"
  }).`;
}

function Debate({ q, verdicts }: { q: QualityReport; verdicts?: { verdict: string }[] }) {
  if (!q.debates.length) return null;
  const last = q.debates[q.debates.length - 1];
  const verdict = verdicts?.[verdicts.length - 1]?.verdict;
  return (
    <section className="card p-5">
      <SectionTitle
        icon={Gavel}
        sub="Before any slide is written, one model argues for the storyline and a model from a different family argues against it. The Partner reads both and decides."
      >
        For and against the storyline
      </SectionTitle>
      <div className="mt-4 grid gap-3 md:grid-cols-2">
        {last.arguments.map((a, i) => {
          const bull = a.stance === "bull";
          return (
            <div key={i} className={cn("rounded-lg border p-3.5", bull ? "border-pass/20" : "border-fail/25")}>
              <p className={cn("flex items-center gap-1.5 text-[12px] font-medium", bull ? "text-pass" : "text-fail")}>
                {bull ? <ThumbsUp className="size-3.5" /> : <ThumbsDown className="size-3.5" />}
                {bull ? "The case for" : "The case against"}
              </p>
              <p className="mt-1.5 text-[13px] leading-relaxed text-fg/90">{a.summary}</p>
              {a.points.length > 0 && (
                <ul className="mt-2 space-y-1">
                  {a.points.slice(0, 5).map((p, k) => (
                    <li key={k} className="flex gap-2 text-[12px] text-muted">
                      <span className="shrink-0 font-mono text-faint">{p.slide_id}</span>
                      {p.point}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>
      {verdict && (
        <p className={cn("mt-3 text-[12.5px]", verdict === "PASS" ? "text-pass" : "text-warn")}>
          {verdict === "PASS"
            ? "The Partner approved the storyline after the debate; its levers and headline were then locked."
            : "The Partner sent the storyline back; only the objections the Partner accepted were acted on."}
        </p>
      )}
    </section>
  );
}

function Critics({ q, gates }: { q: QualityReport; gates?: Gate[][] }) {
  const critics = criticsOf(q);
  const roundGates = gates?.[(q.kept_round || gates.length) - 1] ?? gates?.[gates.length - 1] ?? [];
  if (!critics.length) return null;
  return (
    <section className="card min-w-0 p-5">
      <SectionTitle icon={ListChecks} sub="Seven consulting methods, each a checklist with citations. Findings are fixed or disclosed.">
        Method critics
      </SectionTitle>
      <ul className="mt-4 divide-y divide-line">
        {critics.map((c) => (
          <CriticRow key={c.critic} c={c} gate={roundGates.find((g) => g.gate === `G14-${c.critic}`)} />
        ))}
      </ul>
    </section>
  );
}

function CriticRow({ c, gate }: { c: CriticRound; gate?: Gate }) {
  const [open, setOpen] = useState(false);
  const meta = CRITIC[c.critic] ?? { name: c.critic, method: "" };
  const checks = c.llm?.checks ?? [];
  const textOf = (id: string) => checks.find((x) => x.check.startsWith(`[${id}]`))?.check.replace(/^\[\w+\]\s*/, "");
  const problems = (gate?.issues ?? []) as { slide_id?: string; problem?: string; check?: string }[];
  const ok = c.failed.length === 0;
  return (
    <li className="py-2.5">
      <button onClick={() => setOpen((o) => !o)} className="flex w-full items-start gap-3 text-left">
        {ok ? <Check className="mt-0.5 size-3.5 shrink-0 text-pass" /> : <X className="mt-0.5 size-3.5 shrink-0 text-warn" />}
        <span className="min-w-0 flex-1">
          <span className="text-[13px]">{meta.name}</span>
          <span className="block text-[11.5px] text-faint">{meta.method}</span>
        </span>
        <span className={cn("shrink-0 text-[11.5px]", ok ? "text-pass" : "text-warn")}>
          {ok ? "no findings" : `${c.failed.length} finding${c.failed.length === 1 ? "" : "s"}`}
        </span>
        <ChevronDown className={cn("mt-0.5 size-3.5 shrink-0 text-faint transition", open && "rotate-180")} />
      </button>
      {open && (
        <div className="ml-6 mt-2 space-y-1.5 text-[12px]">
          {c.failed.map((id) => {
            const p = problems.find((x) => x.check === id);
            return (
              <p key={id} className="text-fg/85">
                <span className="mr-2 font-mono text-faint">{id}</span>
                {p?.slide_id && p.slide_id !== "DECK" && <span className="mr-2 font-mono text-faint">{p.slide_id}</span>}
                {p?.problem ?? textOf(id) ?? "Item not met."}
              </p>
            );
          })}
          {checks
            .filter((x) => x.passed)
            .map((x) => (
              <p key={x.check} className="text-muted">
                <Check className="mr-1.5 inline size-3 text-pass" />
                {x.check.replace(/^\[\w+\]\s*/, "")}
              </p>
            ))}
          {gate?.details && <p className="text-faint">{gate.details}</p>}
        </div>
      )}
    </li>
  );
}

function Support({ q }: { q: QualityReport }) {
  const removed = removedClaims(q);
  // The first round checks every claim before anything is deleted: the fairest tally.
  const first: SupportRound | undefined = q.support[0];
  const last: SupportRound | undefined = q.support[q.support.length - 1];
  const verdictsOf = (slide: string, where: string, round: number) => {
    const r = q.support.find((x) => x.round === round);
    if (!r) return [];
    return Object.entries(r.votes)
      .filter(([k]) => k.startsWith(`${slide}.${where}.`) || k === `${slide}.${where}`)
      .flatMap(([, v]) => v);
  };
  const tally = first
    ? Object.values(first.votes).reduce(
        (a, vs) => {
          const v = vs.every((x) => x.verdict === "supported") ? "supported" : vs.every((x) => x.verdict === "unsupported") ? "unsupported" : "mixed";
          a[v] += 1;
          return a;
        },
        { supported: 0, mixed: 0, unsupported: 0 },
      )
    : null;
  return (
    <section className="card min-w-0 p-5">
      <SectionTitle
        icon={Eraser}
        sub="Every factual claim is checked against the exact source quote by two fact-checkers from a different model family. If both say it isn't supported, the claim is deleted before anyone else sees the deck."
      >
        Fact-check deletions
      </SectionTitle>
      {tally && (
        <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-[12.5px]">
          <span className="text-faint">First check:</span>
          <span>
            <b className="font-mono text-pass">{tally.supported}</b> <span className="text-muted">supported by both</span>
          </span>
          <span>
            <b className="font-mono text-warn">{tally.mixed}</b> <span className="text-muted">split or partial</span>
          </span>
          <span>
            <b className="font-mono text-fail">{tally.unsupported}</b> <span className="text-muted">rejected by both</span>
          </span>
        </div>
      )}
      {removed.length === 0 ? (
        <p className="mt-3 flex items-center gap-2 text-[12.5px] text-pass">
          <ShieldCheck className="size-3.5" /> No claim needed deleting.
        </p>
      ) : (
        <ul className="mt-3 space-y-2">
          {removed.map((r) => (
            <li key={`${r.round}-${r.slide_id}-${r.where}`} className="rounded-lg border border-fail/20 bg-fail/[0.04] p-3 text-[12.5px]">
              <p>
                <span className="mr-2 font-mono text-faint">{r.slide_id}</span>
                <span className="text-fg/90">{r.where.replace(".", " column, ").replace("bullet", "bullet ")}</span>
                <span className="ml-2 text-[11px] text-faint">round {r.round}</span>
              </p>
              {verdictsOf(r.slide_id, r.where, r.round)
                .slice(0, 2)
                .map((v, i) => (
                  <p key={i} className="mt-1 text-[11.5px] text-muted">
                    <span className="text-faint">{v.verifier.split(":").pop()}:</span> {v.verdict}
                    {v.reason ? ` · ${v.reason}` : ""}
                  </p>
                ))}
            </li>
          ))}
        </ul>
      )}
      {last?.details && <p className="mt-3 text-[11.5px] text-faint">{last.details}</p>}
    </section>
  );
}

function Panel({ q, manifest }: { q: QualityReport; manifest?: Manifest | null }) {
  const st = manifest?.stability;
  return (
    <section className="card p-5 text-[12.5px]">
      <SectionTitle icon={Sparkles}>Who checked it</SectionTitle>
      <dl className="mt-3 grid gap-x-8 gap-y-2 sm:grid-cols-2">
        <div>
          <dt className="text-[11px] text-faint">Reviewer panel (Partner and CEO sign-off)</dt>
          <dd className="mt-0.5 font-mono text-[12px]">
            {q.judge_panel.map((m, i) => (
              <span key={m + i} className="mr-2">
                {m}
                {i === 0 && q.judge_panel.length > 1 && <span className="text-faint"> (chair)</span>}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-faint">Fact-checkers</dt>
          <dd className="mt-0.5 font-mono text-[12px]">{q.support_verifiers.join(" · ")}</dd>
        </div>
        <div>
          <dt className="text-[11px] text-faint">Consistency across repeated runs</dt>
          <dd className="mt-0.5">
            {st ? (
              <>
                <span className="font-mono">{Math.round(st.score * 100)}%</span>
                <span className="text-muted">
                  {" "}
                  over {st.runs} runs ·{" "}
                  {Object.entries(st.components)
                    .map(([k, v]) => `${k} ${Math.round(v * 100)}%`)
                    .join(" · ")}
                </span>
              </>
            ) : (
              <span className="text-muted">Not measured for this proposal.</span>
            )}
          </dd>
        </div>
        {q.locks && (
          <div>
            <dt className="text-[11px] text-faint">Locked after the Partner approved the storyline</dt>
            <dd className="mt-0.5 text-muted">
              {q.locks.levers.length} levers and the headline
              {q.locks.source && q.locks.source !== "this run" ? ` (from ${q.locks.source})` : ""}; later rounds and client
              changes reuse them.
            </dd>
          </div>
        )}
      </dl>
    </section>
  );
}

/* ------------------------------------------------------------------ gate catalogue */

/** What every gate checks, straight from the engine's catalogue (GET /api/config). */
export function GateCatalogue({ gates }: { gates: GateInfo[] }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="card p-4">
      <button onClick={() => setOpen((o) => !o)} className="flex w-full items-center justify-between text-left">
        <span className="text-[13px]">
          What the {gates.length} gates check <span className="text-faint">· code decides what code can; AI judges the rest</span>
        </span>
        <ChevronDown className={cn("size-4 text-faint transition", open && "rotate-180")} />
      </button>
      {open && (
        <ul className="mt-3 grid gap-x-6 gap-y-1.5 border-t border-line pt-3 md:grid-cols-2">
          {gates.map((g) => (
            <li key={g.gate} className="flex gap-2 text-[12px]">
              <span className="w-24 shrink-0 font-mono text-faint">{g.gate}</span>
              <span className="text-fg/85">
                {g.checks}
                <span className="ml-1.5 text-[10.5px] text-faint">
                  {g.kind === "code" ? "code" : g.kind === "llm" ? "AI" : "code + AI"}
                  {g.blocking ? "" : " · advisory"}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
