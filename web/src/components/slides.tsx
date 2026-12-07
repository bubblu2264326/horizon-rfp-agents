"use client";

import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { BarChart3, ChevronLeft, ChevronRight, FileText, X } from "lucide-react";
import type { BusinessCase, Fact, RfpDoc, Scenario, Slide } from "@/lib/api";
import { cn } from "@/lib/ui";

export interface DeckData {
  slides: Slide[];
  bc?: BusinessCase;
  facts?: Record<string, Fact>;
  rfp?: RfpDoc;
}

const CHART_NAME: Record<string, string> = {
  kpi_realism_table: "KPI realism scorecard",
  benchmark_table: "Benchmarks vs Horizon",
  revenue_bridge: "Revenue bridge",
  benefit_waterfall: "Benefit waterfall",
  investment_profile: "Investment profile vs cap",
  scenario_table: "Scenarios",
  tornado: "Sensitivity (tornado)",
  roadmap_table: "Roadmap & stage gates",
  traceability_table: "Requirement traceability",
};

/** A 16:9 slide drawn with container-relative units so thumbnails and the lightbox share one layout. */
export function SlideCanvas({ slide, deck, index }: { slide: Slide; deck: DeckData; index: number }) {
  const isTitle = slide.layout === "title" || index === 0;
  return (
    <div className="@container relative aspect-video w-full overflow-hidden rounded-[inherit] bg-[#fff] text-[#1b2333]">
      <div className="flex h-[15%] items-center bg-[#14213D] px-[4%]">
        <p className="line-clamp-2 text-[2.15cqw] font-semibold leading-tight text-[#fff]">{slide.title}</p>
      </div>
      {isTitle && !slide.left ? (
        <div className="flex h-[70%] flex-col justify-center px-[6%]">
          <p className="text-[1.5cqw] uppercase tracking-[0.2em] text-[#B5462A]">Horizon Retail Group · Proposal</p>
          <p className="mt-[2%] text-[1.6cqw] leading-relaxed text-[#3b4558]">{slide.right.bullets.slice(0, 4).join(" · ")}</p>
        </div>
      ) : (
        <div className="grid h-[70%] grid-cols-2 gap-[3%] px-[4%] py-[2.5%]">
          <Column block={slide.left} chart={slide.layout !== "two_column" ? slide.chart : null} deck={deck} />
          <Column block={slide.right} />
        </div>
      )}
      <div className="absolute inset-x-0 bottom-[4%] mx-[4%] flex min-h-[9%] items-center rounded-[0.4cqw] bg-[#B5462A]/10 px-[2%]">
        <p className="line-clamp-2 text-[1.25cqw] font-medium leading-snug text-[#8a3520]">{slide.takeaway}</p>
      </div>
      <p className="absolute bottom-[0.8%] right-[2%] font-mono text-[0.9cqw] text-[#8a93a5]">
        {slide.id}
        {slide.evidence_ids.length > 0 && ` · ${slide.evidence_ids.slice(0, 4).join(", ")}`}
      </p>
    </div>
  );
}

function Column({ block, chart, deck }: { block: Slide["left"]; chart?: string | null; deck?: DeckData }) {
  if (chart && deck) return <ChartPanel chart={chart} deck={deck} />;
  if (!block) return <div />;
  return (
    <div className="min-w-0">
      <p className="border-b-[0.15cqw] border-[#B5462A] pb-[1%] text-[1.45cqw] font-semibold text-[#14213D]">{block.heading}</p>
      <ul className="mt-[2.5%] space-y-[1.6%]">
        {block.bullets.slice(0, 6).map((b, i) => (
          <li key={i} className="flex gap-[1.5%] text-[1.2cqw] leading-snug text-[#2c3547]">
            <span className="mt-[0.55cqw] size-[0.5cqw] shrink-0 rounded-full bg-[#B5462A]" />
            <span className="line-clamp-3">{b}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ChartPanel({ chart, deck }: { chart: string; deck: DeckData }) {
  const base = deck.bc?.scenarios?.base;
  let body: React.ReactNode = null;
  if (chart === "investment_profile" && base && deck.bc) {
    const cap = deck.bc.cap_usd_m;
    const yrs = base.cost;
    const max = Math.max(...yrs, cap / 3) * 1.15;
    body = (
      <Bars
        items={yrs.map((v, i) => ({ label: `Y${i + 1}`, value: v, display: `$${v.toFixed(2)}M` }))}
        max={max}
        footer={`Total $${base.cost_total.toFixed(2)}M of $${cap}M cap`}
      />
    );
  } else if (chart === "benefit_waterfall" && base) {
    const names: Record<string, string> = { L1: "Waste", L2: "Lost sales", L3H: "Holding cost", L3: "Inventory cash" };
    const items = Object.entries(names)
      .filter(([k]) => base.lever_flows[k])
      .map(([k, n]) => {
        const v = base.lever_flows[k].reduce((a, b) => a + b, 0);
        return { label: n, value: v, display: `$${v.toFixed(1)}M` };
      });
    body = <Bars items={items} max={Math.max(...items.map((i) => i.value)) * 1.15} footer="3-year benefit by lever, base case" />;
  } else if (chart === "scenario_table" && deck.bc) {
    const s = deck.bc.scenarios;
    const rows: [string, (x: Scenario) => string][] = [
      ["Investment", (x) => `$${x.cost_total.toFixed(2)}M`],
      ["NPV (cash)", (x) => `$${x.npv_cash.toFixed(2)}M`],
      ["NPV (P&L)", (x) => `$${x.npv_pl.toFixed(2)}M`],
      ["Y3 run-rate", (x) => `$${x.runrate_y3.toFixed(2)}M`],
    ];
    body = (
      <Table head={["", "Low", "Base", "High"]} rows={rows.map(([n, f]) => [n, f(s.low), f(s.base), f(s.high)])} />
    );
  } else if (chart === "kpi_realism_table" && deck.rfp && deck.facts) {
    const f = deck.facts;
    body = (
      <Table
        head={["KPI", "Today", "Target", "Evidence", "Verdict"]}
        rows={deck.rfp.kpis.map((k) => {
          const s = k.id.slice(2).toLowerCase();
          return [k.name, f[`kpi.${s}.today`]?.display, f[`kpi.${s}.target`]?.display, f[`real.${s}.range`]?.display ?? "–", f[`real.${s}.verdict`]?.display ?? "–"];
        })}
        verdictCol={4}
      />
    );
  } else if (chart === "tornado" && deck.bc?.tornado) {
    const t = deck.bc.tornado.slice(0, 5);
    const max = Math.max(...t.map((x) => Math.max(Math.abs(x.npv_cash_low), Math.abs(x.npv_cash_high))));
    body = (
      <div className="mt-[3%] space-y-[2.5%]">
        {t.map((x) => (
          <div key={x.assumption} className="flex items-center gap-[2%] text-[1.05cqw]">
            <span className="w-[30%] truncate text-[#2c3547]">{x.assumption}</span>
            <div className="relative h-[1.6cqw] flex-1">
              <span className="absolute inset-y-0 left-1/2 w-px bg-[#c5cad3]" />
              <span className="absolute inset-y-0 right-1/2 rounded-l-sm bg-[#B5462A]" style={{ width: `${(Math.abs(x.npv_cash_low) / max) * 50}%` }} />
              <span className="absolute inset-y-0 left-1/2 rounded-r-sm bg-[#14213D]" style={{ width: `${(Math.abs(x.npv_cash_high) / max) * 50}%` }} />
            </div>
          </div>
        ))}
        <p className="text-[0.95cqw] text-[#8a93a5]">Swing in cash NPV, low vs high assumption ($M)</p>
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-[1%] border-b-[0.15cqw] border-[#B5462A] pb-[1%] text-[1.45cqw] font-semibold text-[#14213D]">
        {CHART_NAME[chart] ?? chart}
      </p>
      {body ?? (
        <div className="mt-[4%] grid h-[70%] place-items-center rounded-[0.4cqw] border border-dashed border-[#c5cad3] text-[1.1cqw] text-[#8a93a5]">
          <span className="flex items-center gap-[1cqw]">
            <BarChart3 className="size-[1.6cqw]" /> Native chart in the .pptx
          </span>
        </div>
      )}
    </div>
  );
}

function Bars({ items, max, footer }: { items: { label: string; value: number; display: string }[]; max: number; footer: string }) {
  return (
    <div className="mt-[3%]">
      <div className="flex h-[17cqw] items-end gap-[4%] border-b border-[#c5cad3] px-[2%]">
        {items.map((it, i) => (
          <div key={it.label} className="flex h-full flex-1 flex-col items-center justify-end">
            <span className="mb-[0.4cqw] text-[1cqw] font-medium text-[#14213D]">{it.display}</span>
            <motion.div
              initial={{ height: 0 }}
              whileInView={{ height: `${(it.value / max) * 100}%` }}
              viewport={{ once: true }}
              transition={{ delay: i * 0.08, type: "spring", stiffness: 90, damping: 16 }}
              className="w-full rounded-t-[0.3cqw] bg-gradient-to-t from-[#14213D] to-[#2b4170]"
            />
          </div>
        ))}
      </div>
      <div className="flex gap-[4%] px-[2%] pt-[0.6cqw]">
        {items.map((it) => (
          <span key={it.label} className="flex-1 truncate text-center text-[0.95cqw] text-[#5b6475]">{it.label}</span>
        ))}
      </div>
      <p className="mt-[1.5%] text-[0.95cqw] text-[#8a93a5]">{footer}</p>
    </div>
  );
}

function Table({ head, rows, verdictCol }: { head: string[]; rows: (string | undefined)[][]; verdictCol?: number }) {
  const tone = (v?: string) =>
    v === "Realistic" ? "text-[#1f7a4d]" : v === "Stretch" ? "text-[#a86b00]" : v === "Unrealistic" ? "text-[#b3261e]" : "";
  return (
    <table className="mt-[2.5%] w-full text-[1cqw]">
      <thead>
        <tr className="bg-[#14213D] text-[#fff]">
          {head.map((h) => (
            <th key={h} className="px-[1.2%] py-[0.5cqw] text-left font-medium">{h}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className={i % 2 ? "bg-[#f3f4f7]" : ""}>
            {r.map((c, j) => (
              <td key={j} className={cn("truncate px-[1.2%] py-[0.45cqw] text-[#2c3547]", j === verdictCol && cn("font-semibold", tone(c)))}>
                {c}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function SlideGrid({ deck, initial = null }: { deck: DeckData; initial?: number | null }) {
  const [open, setOpen] = useState<number | null>(initial);
  useEffect(() => {
    if (open == null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(null);
      if (e.key === "ArrowRight") setOpen((o) => (o == null ? o : Math.min(deck.slides.length - 1, o + 1)));
      if (e.key === "ArrowLeft") setOpen((o) => (o == null ? o : Math.max(0, o - 1)));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, deck.slides.length]);

  return (
    <>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {deck.slides.map((s, i) => (
          <motion.button
            key={s.id}
            layoutId={`slide-${s.id}`}
            onClick={() => setOpen(i)}
            initial={{ opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: i * 0.04, type: "spring", stiffness: 200, damping: 24 }}
            whileHover={{ y: -3 }}
            className="group relative overflow-hidden rounded-xl text-left shadow-[0_0_0_1px_rgba(255,255,255,0.08),0_10px_30px_-10px_rgba(0,0,0,0.6)]"
          >
            <SlideCanvas slide={s} deck={deck} index={i} />
            <div className="pointer-events-none absolute inset-0 rounded-xl ring-1 ring-inset ring-transparent transition group-hover:ring-brand/60" />
            {s.revision > 0 && (
              <span className="absolute right-2 top-2 rounded-full bg-black/70 px-2 py-0.5 font-mono text-[10px] text-strategy backdrop-blur">
                rev {s.revision}
              </span>
            )}
          </motion.button>
        ))}
      </div>
      <AnimatePresence>
        {open != null && (
          <motion.div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-6 backdrop-blur-md"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setOpen(null)}
          >
            <div className="flex w-full max-w-6xl gap-5" onClick={(e) => e.stopPropagation()}>
              <motion.div layoutId={`slide-${deck.slides[open].id}`} className="flex-1 overflow-hidden rounded-xl shadow-2xl">
                <SlideCanvas slide={deck.slides[open]} deck={deck} index={open} />
              </motion.div>
              <SlideInspector slide={deck.slides[open]} />
            </div>
            <div className="absolute bottom-6 left-1/2 flex -translate-x-1/2 items-center gap-3 text-sm text-muted">
              <button onClick={(e) => { e.stopPropagation(); setOpen(Math.max(0, open - 1)); }} className="rounded-full p-2 hover:bg-white/10"><ChevronLeft className="size-4" /></button>
              <span className="font-mono text-xs">{open + 1} / {deck.slides.length}</span>
              <button onClick={(e) => { e.stopPropagation(); setOpen(Math.min(deck.slides.length - 1, open + 1)); }} className="rounded-full p-2 hover:bg-white/10"><ChevronRight className="size-4" /></button>
            </div>
            <button className="absolute right-5 top-5 rounded-full p-2 text-muted hover:bg-white/10" onClick={() => setOpen(null)}>
              <X className="size-5" />
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}

function SlideInspector({ slide }: { slide: Slide }) {
  return (
    <motion.aside
      initial={{ opacity: 0, x: 20 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ delay: 0.1 }}
      className="hidden max-h-[80vh] w-80 shrink-0 overflow-y-auto rounded-xl border border-line bg-panel p-4 text-[12px] lg:block"
    >
      <p className="text-[11px] uppercase tracking-[0.08em] text-faint">Must prove</p>
      <p className="mt-1 text-fg/90">{slide.must_prove}</p>
      <p className="mt-4 text-[11px] uppercase tracking-[0.08em] text-faint">Requirements</p>
      <div className="mt-1 flex flex-wrap gap-1">
        {slide.requirement_ids.map((r) => (
          <span key={r} className="rounded bg-white/5 px-1.5 py-0.5 font-mono text-[10px] text-muted">{r}</span>
        ))}
      </div>
      <p className="mt-4 text-[11px] uppercase tracking-[0.08em] text-faint">Evidence</p>
      <div className="mt-1 flex flex-wrap gap-1">
        {slide.evidence_ids.length ? slide.evidence_ids.map((r) => (
          <span key={r} className="rounded bg-research/10 px-1.5 py-0.5 font-mono text-[10px] text-research">{r}</span>
        )) : <span className="text-faint">none</span>}
      </div>
      {slide.facts.length > 0 && (
        <>
          <p className="mt-4 text-[11px] uppercase tracking-[0.08em] text-faint">Numbers on this slide</p>
          <ul className="mt-1 space-y-1.5">
            {slide.facts.map((f) => (
              <li key={f.key} className="flex items-baseline gap-2">
                <span className="font-mono text-fg">{f.display}</span>
                <span className="truncate text-muted" title={f.description}>{f.description}</span>
                <span className="ml-auto shrink-0 rounded bg-white/5 px-1 font-mono text-[9px] text-faint">{f.provenance}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {slide.assumption_flags.length > 0 && (
        <>
          <p className="mt-4 text-[11px] uppercase tracking-[0.08em] text-faint">Assumptions flagged</p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-muted">
            {slide.assumption_flags.map((a, i) => <li key={i}>{a}</li>)}
          </ul>
        </>
      )}
      {slide.notes && (
        <>
          <p className="mt-4 flex items-center gap-1 text-[11px] uppercase tracking-[0.08em] text-faint"><FileText className="size-3" /> Speaker notes</p>
          <p className="mt-1 whitespace-pre-line leading-relaxed text-muted">{slide.notes}</p>
        </>
      )}
    </motion.aside>
  );
}
