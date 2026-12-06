"use client";

import { motion } from "motion/react";
import { ArrowRight, CircleAlert, GitCompareArrows, Quote, ShieldCheck } from "lucide-react";
import type { ChangeReport, CritiqueRound, Fact, Manifest, QualityReport, RequirementDiff, Run } from "@/lib/api";
import type { StreamState } from "@/lib/run-stream";
import { cn, kpiValue } from "@/lib/ui";
import { SlideCanvas, type DeckData } from "./slides";
import { TrustSummary } from "./quality";

const VERDICT_STYLE: Record<string, { cls: string; note: string }> = {
  Realistic: { cls: "bg-pass/10 text-pass border-pass/25", note: "Evidence supports it" },
  Stretch: { cls: "bg-warn/10 text-warn border-warn/25", note: "Possible with strong execution" },
  Unrealistic: { cls: "bg-fail/10 text-fail border-fail/25", note: "Beyond what evidence supports" },
};

const fade = (i = 0) => ({
  initial: { opacity: 0, y: 14 },
  animate: { opacity: 1, y: 0 },
  transition: { delay: i * 0.07, duration: 0.5, ease: [0.16, 1, 0.3, 1] as const },
});

export function Overview({
  run,
  deck,
  s,
  critiques,
  change,
  diff,
  quality,
  manifest,
  withheld,
  onOpen,
}: {
  run: Run | null;
  deck: DeckData;
  s: StreamState;
  critiques?: CritiqueRound[];
  change?: ChangeReport;
  diff?: RequirementDiff;
  quality?: QualityReport;
  manifest?: Manifest;
  withheld?: boolean;
  onOpen: (tab: "slides" | "quality" | "changes", slide?: number) => void;
}) {
  const facts = deck.facts ?? {};
  const f = (k: string) => (facts[k] as Fact | undefined)?.display;
  // Older runs logged the storyline before numbers were filled in.
  const fill = (text: string) => text.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (m, k: string) => f(k) ?? m);
  const first = deck.slides[0];
  const last = s.gates[s.gates.length - 1];
  const passed = last?.gates.filter((g) => g.passed).length ?? run?.summary?.gates_passed ?? 0;
  const total = last?.gates.length ?? run?.summary?.gates_total ?? 0;
  const open = run?.summary?.open_issues ?? 0;
  const ready = total > 0 && passed === total && !open;
  const finalReview = critiques?.[critiques.length - 1];

  const kpis = (deck.rfp?.kpis ?? []).map((k) => {
    const key = k.id.replace(/^K-/, "").toLowerCase();
    return { k, range: f(`real.${key}.range`), verdict: f(`real.${key}.verdict`) };
  });
  const counts = kpis.reduce<Record<string, number>>((a, x) => ((a[x.verdict ?? "?"] = (a[x.verdict ?? "?"] ?? 0) + 1), a), {});
  const base = deck.bc?.scenarios?.base;
  const cap = deck.bc?.cap_usd_m;

  return (
    <div className="space-y-6">
      {/* Verdict */}
      <motion.div
        {...fade(0)}
        className={cn(
          "flex flex-wrap items-center gap-4 rounded-2xl border p-4 md:p-5",
          ready ? "border-pass/25 bg-pass/[0.06]" : "border-warn/25 bg-warn/[0.06]",
        )}
      >
        <span className={cn("grid size-10 place-items-center rounded-xl", ready ? "bg-pass/15 text-pass" : "bg-warn/15 text-warn")}>
          {ready ? <ShieldCheck className="size-5" /> : <CircleAlert className="size-5" />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-medium">
            {!ready
              ? "Needs a look before sending"
              : withheld
                ? "Checks passed: waiting for a named reviewer to release it"
                : "Ready for partner review"}
          </p>
          <p className="mt-0.5 text-[13px] text-muted">
            {passed} of {total} quality checks passed
            {s.gates.length > 0 && ` after ${s.gates.length} review round${s.gates.length > 1 ? "s" : ""}`}
            {open ? `, ${open} issue${open > 1 ? "s" : ""} disclosed in the speaker notes` : ", no open issues"}.
          </p>
        </div>
        <button onClick={() => onOpen("quality")} className="inline-flex items-center gap-1 text-[12.5px] text-muted hover:text-fg">
          See the review <ArrowRight className="size-3.5" />
        </button>
      </motion.div>

      {quality && (
        <motion.div {...fade(1)}>
          <p className="mb-2 text-[12px] font-medium text-muted">Why you can trust this deck</p>
          <TrustSummary q={quality} manifest={manifest} onOpen={() => onOpen("quality")} />
        </motion.div>
      )}

      {/* What changed (client change) */}
      {diff && change && (
        <motion.section {...fade(1)} className="card p-5 md:p-6">
          <p className="flex items-center gap-2 text-[12px] font-medium text-strategy">
            <GitCompareArrows className="size-3.5" /> Client change applied
          </p>
          <p className="mt-2 text-[16px]">{diff.summary}</p>
          <p className="mt-2 text-[13px] text-muted">
            {change.changed.length} slides rewritten, {change.added.length} added, {change.removed.length} removed.
          </p>
          <button
            onClick={() => onOpen("changes")}
            className="mt-3 inline-flex items-center gap-1 text-[12.5px] text-muted hover:text-fg"
          >
            Compare with the previous version <ArrowRight className="size-3.5" />
          </button>
        </motion.section>
      )}

      {/* The answer */}
      {first && (
        <motion.section {...fade(2)} className="card relative overflow-hidden p-6 md:p-8">
          <Quote className="absolute right-6 top-6 size-16 text-white/[0.03]" />
          <p className="text-[12px] font-medium text-muted">Our recommendation</p>
          <h2 className="mt-3 max-w-3xl text-[22px] font-semibold leading-snug tracking-tight md:text-[28px]">{first.title}</h2>
          {first.takeaway && (
            <p className="mt-4 max-w-3xl border-l-2 border-brand pl-4 text-[15px] leading-relaxed text-fg/90">{first.takeaway}</p>
          )}
          {s.storyline?.governing_thought && (
            <p className="mt-5 max-w-3xl text-[13.5px] leading-relaxed text-muted">{fill(s.storyline.governing_thought)}</p>
          )}
        </motion.section>
      )}

      <div className="grid gap-6 xl:grid-cols-[1.4fr_1fr]">
        {/* Targets */}
        <motion.section {...fade(3)} className="card min-w-0 p-5 md:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <p className="text-[15px] font-medium">Which targets are realistic?</p>
            <p className="text-[12px] text-faint">
              {["Realistic", "Stretch", "Unrealistic"]
                .filter((v) => counts[v])
                .map((v) => `${counts[v]} ${v.toLowerCase()}`)
                .join(" · ")}
            </p>
          </div>
          <p className="mt-1 text-[12.5px] text-muted">
            Each client target compared with what comparable retailers achieved. The verdict is calculated, not chosen by the AI.
          </p>
          {/* Phones: one row per target, verdict first */}
          <ul className="mt-4 divide-y divide-line sm:hidden">
            {kpis.map(({ k, range, verdict }) => (
              <li key={k.id} className="py-3">
                <div className="flex items-center justify-between gap-3">
                  <span className="text-[13.5px]">{k.name}</span>
                  {verdict && (
                    <span className={cn("shrink-0 rounded-full border px-2 py-0.5 text-[11px]", VERDICT_STYLE[verdict]?.cls)}>
                      {verdict}
                    </span>
                  )}
                </div>
                <p className="mt-1 font-mono text-[11.5px] text-muted">
                  {kpiValue(k.today, k.unit)} → {kpiValue(k.target, k.unit)}
                  <span className="text-faint"> · evidence {range ?? "–"}</span>
                </p>
              </li>
            ))}
          </ul>
          <div className="mt-4 hidden overflow-x-auto sm:block">
            <table className="w-full min-w-[520px] text-[13px]">
              <thead>
                <tr className="text-left text-[11px] text-faint">
                  <th className="pb-2 font-normal">Measure</th>
                  <th className="pb-2 text-right font-normal">Today</th>
                  <th className="pb-2 text-right font-normal">Client target</th>
                  <th className="pb-2 text-right font-normal">Evidence says</th>
                  <th className="pb-2 pl-4 font-normal">Verdict</th>
                </tr>
              </thead>
              <tbody>
                {kpis.map(({ k, range, verdict }, i) => (
                  <motion.tr
                    key={k.id}
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ delay: 0.3 + i * 0.04 }}
                    className="border-t border-line"
                  >
                    <td className="py-2.5 pr-3">{k.name}</td>
                    <td className="py-2.5 text-right font-mono text-muted">{kpiValue(k.today, k.unit)}</td>
                    <td className="py-2.5 text-right font-mono">{kpiValue(k.target, k.unit)}</td>
                    <td className="whitespace-nowrap py-2.5 text-right font-mono text-muted">{range ?? "–"}</td>
                    <td className="py-2.5 pl-4">
                      {verdict && (
                        <span
                          title={VERDICT_STYLE[verdict]?.note}
                          className={cn("rounded-full border px-2 py-0.5 text-[11px]", VERDICT_STYLE[verdict]?.cls)}
                        >
                          {verdict}
                        </span>
                      )}
                    </td>
                  </motion.tr>
                ))}
              </tbody>
            </table>
          </div>
        </motion.section>

        {/* Money */}
        <motion.section {...fade(4)} className="card flex min-w-0 flex-col p-5 md:p-6">
          <p className="text-[15px] font-medium">The business case</p>
          <p className="mt-1 text-[12.5px] text-muted">Base case over three years, in US dollars.</p>
          {base && cap ? (
            <>
              <div className="mt-5">
                <div className="flex items-baseline justify-between text-[13px]">
                  <span className="text-muted">Investment</span>
                  <span className="font-mono">
                    ${base.cost_total.toFixed(2)}M <span className="text-faint">of ${cap}M cap</span>
                  </span>
                </div>
                <div className="mt-2 h-2.5 overflow-hidden rounded-full bg-white/[0.06]">
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${Math.min(100, (base.cost_total / cap) * 100)}%` }}
                    transition={{ delay: 0.4, type: "spring", stiffness: 60, damping: 16 }}
                    className="h-full rounded-full bg-gradient-to-r from-brand to-[#f59e6b]"
                  />
                </div>
              </div>
              <dl className="mt-6 grid grid-cols-2 gap-3">
                <Money label="Value created (NPV)" value={base.npv_cash} />
                <Money label="Yearly benefit by year 3" value={base.runrate_y3} />
                {deck.bc?.scenarios.low && <Money label="If it goes badly" value={deck.bc.scenarios.low.npv_cash} muted />}
                {deck.bc?.scenarios.high && <Money label="If it goes well" value={deck.bc.scenarios.high.npv_cash} muted />}
              </dl>
            </>
          ) : (
            <p className="mt-4 text-[13px] text-faint">Business case not available for this proposal.</p>
          )}
          {finalReview && (
            <div className="mt-auto space-y-2 border-t border-line pt-4 text-[12.5px]">
              <ReviewLine who="Partner" verdict={finalReview.partner.verdict} />
              <ReviewLine who="Client CEO" verdict={finalReview.ceo.verdict} />
            </div>
          )}
        </motion.section>
      </div>

      {/* Slides preview */}
      <motion.section {...fade(5)}>
        <div className="mb-3 flex items-baseline justify-between">
          <p className="text-[15px] font-medium">The deck</p>
          <button onClick={() => onOpen("slides")} className="inline-flex items-center gap-1 text-[12.5px] text-muted hover:text-fg">
            View all {deck.slides.length} slides <ArrowRight className="size-3.5" />
          </button>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {deck.slides.slice(0, 3).map((sl, i) => (
            <motion.button
              key={sl.id}
              whileHover={{ y: -3 }}
              onClick={() => onOpen("slides", i)}
              className="overflow-hidden rounded-xl text-left shadow-[0_0_0_1px_rgba(255,255,255,0.08),0_10px_30px_-10px_rgba(0,0,0,0.6)]"
            >
              <SlideCanvas slide={sl} deck={deck} index={i} />
            </motion.button>
          ))}
        </div>
      </motion.section>
    </div>
  );
}

function Money({ label, value, muted }: { label: string; value: number; muted?: boolean }) {
  const neg = value < 0;
  return (
    <div className="rounded-xl border border-line bg-white/[0.02] p-3">
      <dt className="text-[11px] text-faint">{label}</dt>
      <dd className={cn("mt-1 font-mono text-[17px]", muted ? "text-muted" : "text-fg", neg && "text-fail")}>
        {neg ? "−" : ""}${Math.abs(value).toFixed(1)}M
      </dd>
    </div>
  );
}

function ReviewLine({ who, verdict }: { who: string; verdict: string }) {
  const ok = verdict === "PASS";
  return (
    <div className="flex items-center justify-between">
      <span className="text-muted">{who} review</span>
      <span className={ok ? "text-pass" : "text-warn"}>{ok ? "✓ Approved" : "Asked for changes"}</span>
    </div>
  );
}
