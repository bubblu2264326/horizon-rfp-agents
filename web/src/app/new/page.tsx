"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  ArrowLeft,
  ArrowRight,
  Building2,
  Check,
  CircleAlert,
  FileText,
  FileUp,
  Info,
  LoaderCircle,
  Play,
  Sparkles,
  TriangleAlert,
  X,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { AppShell, useStartProposal } from "@/components/shell";
import { api, type BriefDraft, type DraftKpi, type IntakeCheck, type RfpDoc } from "@/lib/api";
import { useRfp } from "@/lib/use-api";
import { cn, kpiValue } from "@/lib/ui";

/** The engine's eight measures, in the order its business case reads them (intake.CANONICAL). */
const CANONICAL: { id: DraftKpi["canonical"]; name: string; unit: string; better: "higher" | "lower" }[] = [
  { id: "K-REV", name: "Annual revenue", unit: "$M", better: "higher" },
  { id: "K-GM", name: "Gross margin", unit: "%", better: "higher" },
  { id: "K-WASTE", name: "Product wastage", unit: "$M", better: "lower" },
  { id: "K-LOST", name: "Lost sales (stockouts)", unit: "$M", better: "lower" },
  { id: "K-INV", name: "Average inventory", unit: "$M", better: "lower" },
  { id: "K-FA", name: "Forecast accuracy", unit: "%", better: "higher" },
  { id: "K-OSA", name: "On-shelf availability", unit: "%", better: "higher" },
  { id: "K-OTD", name: "Supplier on-time delivery", unit: "%", better: "higher" },
];

const STEPS = ["Choose the brief", "Check what we understood", "Options and generate"];
const ACCEPT = ".txt,.md,.markdown,.pdf,.docx";

type Source = "sample" | "own";

/** Every engine measure gets a row (blank when the brief is silent), then any extra KPIs the brief names. */
function normalise(d: BriefDraft): BriefDraft {
  const byId = new Map(d.kpis.filter((k) => k.canonical !== "other").map((k) => [k.canonical, k]));
  const rows: DraftKpi[] = CANONICAL.map(
    (c) => byId.get(c.id) ?? { canonical: c.id, name: c.name, unit: c.unit, today: null, target: null, better: c.better },
  );
  const used = new Set(rows);
  const extra = d.kpis.filter((k) => !used.has(k));
  return { ...d, kpis: [...rows, ...extra.map((k) => ({ ...k, canonical: "other" as const }))] };
}

export default function NewProposalPage() {
  const [step, setStep] = useState(0);
  const [source, setSource] = useState<Source | null>(null);
  const [draft, setDraft] = useState<BriefDraft | null>(null);
  const [check, setCheck] = useState<IntakeCheck | null>(null);
  const [rfp, setRfp] = useState<RfpDoc | null>(null);
  const sample = useRfp();

  const ready = source === "sample" ? !!sample : !!check?.ready && !!rfp;

  return (
    <AppShell>
      <div className="mx-auto max-w-4xl px-6 pb-24 pt-10 md:px-10">
        <p className="text-[12px] text-faint">New proposal</p>
        <h1 className="mt-1 text-[28px] font-semibold tracking-tight">Turn a client brief into a reviewed proposal</h1>
        <p className="mt-2 max-w-2xl text-[14px] leading-relaxed text-muted">
          Give the agents the client&apos;s RFP or brief. They research it, build the business case and write the deck; you
          check what they understood first, and review the result before it goes anywhere.
        </p>

        <ol className="mt-8 grid gap-2 sm:grid-cols-3">
          {STEPS.map((s, i) => (
            <li
              key={s}
              className={cn(
                "flex items-center gap-2.5 rounded-xl border px-3 py-2.5 text-[12.5px] transition",
                i === step ? "border-brand/50 bg-brand/[0.06] text-fg" : i < step ? "border-line text-muted" : "border-line text-faint",
              )}
            >
              <span
                className={cn(
                  "grid size-5 shrink-0 place-items-center rounded-full font-mono text-[10.5px]",
                  i < step ? "bg-pass/20 text-pass" : i === step ? "bg-brand text-[#fff]" : "bg-white/5",
                )}
              >
                {i < step ? <Check className="size-3" /> : i + 1}
              </span>
              {s}
            </li>
          ))}
        </ol>

        <AnimatePresence mode="wait">
          <motion.div
            key={step}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.25 }}
            className="mt-8"
          >
            {step === 0 && (
              <ChooseBrief
                source={source}
                setSource={setSource}
                onRead={(r) => {
                  setDraft(normalise(r.draft));
                  setCheck(r.check);
                  setRfp(r.rfp);
                  setStep(1);
                }}
                onSample={() => setStep(1)}
              />
            )}
            {step === 1 && source === "sample" && <SampleSummary rfp={sample} />}
            {step === 1 && source === "own" && draft && (
              <EditDraft draft={draft} setDraft={setDraft} check={check} setCheck={setCheck} setRfp={setRfp} />
            )}
            {step === 2 && <Generate source={source!} rfp={source === "own" ? rfp : null} check={check} />}
          </motion.div>
        </AnimatePresence>

        {step > 0 && (
          <div className="mt-8 flex items-center justify-between border-t border-line pt-5">
            <button
              onClick={() => setStep(step - 1)}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-[13px] text-muted transition hover:text-fg"
            >
              <ArrowLeft className="size-3.5" /> Back
            </button>
            {step === 1 && (
              <div className="flex items-center gap-3">
                {!ready && source === "own" && (
                  <span className="text-[12px] text-warn">Fill in the items marked required to continue</span>
                )}
                <button
                  onClick={() => setStep(2)}
                  disabled={!ready}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink transition hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Looks right <ArrowRight className="size-3.5" />
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </AppShell>
  );
}

/* ------------------------------------------------------------------ step 1 */

function ChooseBrief({
  source,
  setSource,
  onRead,
  onSample,
}: {
  source: Source | null;
  setSource: (s: Source) => void;
  onRead: (r: Awaited<ReturnType<typeof api.intake>>) => void;
  onSample: () => void;
}) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<{ name: string; b64: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  async function pick(f: File) {
    if (f.size > 10 * 1024 * 1024) return toast.error("File larger than 10 MB");
    const ext = f.name.toLowerCase().split(".").pop() ?? "";
    if (["txt", "md", "markdown"].includes(ext)) {
      setText(await f.text()); // plain text goes into the box, where it can be read and trimmed
      setFile(null);
      return;
    }
    if (!["pdf", "docx"].includes(ext)) return toast.error("Use a .txt, .md, .pdf or .docx file");
    const b64 = await new Promise<string>((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(String(r.result).split(",", 2)[1] ?? "");
      r.onerror = () => rej(r.error);
      r.readAsDataURL(f);
    });
    setFile({ name: f.name, b64 });
  }

  async function read() {
    setBusy(true);
    try {
      onRead(await api.intake({ text, ...(file ? { file_name: file.name, file_b64: file.b64 } : {}) }));
    } catch (e) {
      toast.error("Could not read the brief", { description: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const canRead = (text.trim().length > 40 || !!file) && !busy;
  return (
    <div className="grid gap-4 md:grid-cols-[1fr_1.4fr]">
      <button
        onClick={() => setSource("sample")}
        className={cn(
          "card flex flex-col p-5 text-left transition hover:border-line-strong",
          source === "sample" && "border-brand/60 bg-brand/[0.04]",
        )}
      >
        <span className="grid size-10 place-items-center rounded-xl border border-line-strong bg-white/[0.03]">
          <Building2 className="size-5 text-muted" />
        </span>
        <p className="mt-4 text-[15px] font-medium">Use the sample brief</p>
        <p className="mt-1 text-[13px] text-muted">Horizon Retail Group, GCC grocery retailer (KSA + UAE)</p>
        <p className="mt-3 text-[12px] leading-relaxed text-faint">
          The case this system was built and tested on. A recorded run can be replayed instantly for free.
        </p>
        {source === "sample" && (
          <span
            onClick={(e) => {
              e.stopPropagation();
              onSample();
            }}
            className="mt-5 inline-flex w-fit items-center gap-1.5 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink transition hover:bg-white"
          >
            Continue <ArrowRight className="size-3.5" />
          </span>
        )}
      </button>

      <div
        onClick={() => setSource("own")}
        className={cn(
          "card flex cursor-pointer flex-col p-5 transition hover:border-line-strong",
          source === "own" && "border-brand/60 bg-brand/[0.04]",
        )}
      >
        <span className="grid size-10 place-items-center rounded-xl border border-line-strong bg-white/[0.03]">
          <FileText className="size-5 text-muted" />
        </span>
        <p className="mt-4 text-[15px] font-medium">Paste or upload your client&apos;s brief</p>
        <p className="mt-1 text-[12px] leading-relaxed text-faint">
          The RFP, an email or meeting notes. Best results for retail, grocery and distribution supply-chain work.
        </p>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onFocus={() => setSource("own")}
          rows={8}
          placeholder={"e.g. Northwind Grocers, 80 supermarkets in the UAE, $320M revenue. Waste is $11M a year and we want to halve it; stockouts cost $20M…"}
          className="mt-4 w-full resize-y rounded-lg border border-line bg-black/20 p-3 text-[13px] leading-relaxed outline-none placeholder:text-faint focus:border-line-strong"
        />
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void pick(f);
              e.target.value = "";
            }}
          />
          <button
            onClick={(e) => {
              e.stopPropagation();
              setSource("own");
              input.current?.click();
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[12px] text-muted transition hover:bg-white/[0.04] hover:text-fg"
          >
            <FileUp className="size-3.5" /> Upload .txt .md .pdf .docx
          </button>
          {file && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-[11.5px] text-muted">
              {file.name}
              <button aria-label="Remove file" onClick={() => setFile(null)}>
                <X className="size-3" />
              </button>
            </span>
          )}
          <button
            onClick={(e) => {
              e.stopPropagation();
              void read();
            }}
            disabled={!canRead}
            className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink transition hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy ? <LoaderCircle className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
            {busy ? "Reading the brief…" : "Read the brief"}
          </button>
        </div>
        <p className="mt-2 text-[11px] text-faint">
          One AI call, about a cent and up to a minute. Nothing is invented: anything the brief doesn&apos;t say is left
          blank for you to fill in.
        </p>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ step 2: sample */

function SampleSummary({ rfp }: { rfp: RfpDoc | null }) {
  if (!rfp) return <div className="card h-72 animate-pulse" />;
  const p = rfp.profile ?? {};
  return (
    <div className="card p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-[18px] font-semibold">{rfp.client}</p>
        <p className="text-[12px] text-muted">
          {p.sector} · {rfp.region ?? "global"} · ${p.revenue_usd_m}M revenue · {p.stores} stores
        </p>
      </div>
      <Coverage c={{ level: "strong", note: "Grocery / food retail: the evidence base and benchmarks fit this case." }} />
      <div className="mt-5 grid gap-6 md:grid-cols-2">
        <div>
          <p className="text-[12px] font-medium text-muted">Targets (today → 3 years)</p>
          <ul className="mt-2 space-y-1.5 text-[13px]">
            {rfp.kpis.map((k) => (
              <li key={k.id} className="flex justify-between gap-3 border-t border-line pt-1.5">
                <span>{k.name}</span>
                <span className="font-mono text-muted">
                  {kpiValue(k.today, k.unit)} → <span className="text-fg">{kpiValue(k.target, k.unit)}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <p className="text-[12px] font-medium text-muted">Scope</p>
          <ul className="mt-2 space-y-1 text-[13px]">
            {rfp.requirements
              .filter((r) => r.category === "scope")
              .map((r) => (
                <li key={r.id}>· {r.text}</li>
              ))}
          </ul>
          <p className="mt-4 text-[12px] font-medium text-muted">Hard constraints</p>
          <ul className="mt-2 space-y-1 text-[13px]">
            {(rfp.constraints ?? []).map((c) => (
              <li key={c.id}>· {c.text}</li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ step 2: own brief */

function Coverage({ c }: { c: IntakeCheck["coverage"] }) {
  const tone =
    c.level === "strong"
      ? "border-pass/25 bg-pass/[0.05] text-pass"
      : c.level === "partial"
        ? "border-warn/25 bg-warn/[0.05] text-warn"
        : "border-fail/30 bg-fail/[0.05] text-fail";
  const label = c.level === "strong" ? "Strong evidence fit" : c.level === "partial" ? "Partial evidence fit" : "Lower confidence";
  return (
    <div className={cn("mt-4 flex gap-2.5 rounded-lg border p-3 text-[12.5px] leading-relaxed", tone)}>
      <Info className="mt-0.5 size-4 shrink-0" />
      <span>
        <span className="font-medium">{label}.</span> <span className="text-fg/80">{c.note}</span>
      </span>
    </div>
  );
}

const lines = (v: string) => v.split("\n").map((s) => s.trim()).filter(Boolean);
const num = (v: string) => (v.trim() === "" || Number.isNaN(Number(v)) ? null : Number(v));

function Field({
  label,
  value,
  onChange,
  type = "text",
  required,
  hint,
  className,
}: {
  label: string;
  value: string | number | null;
  onChange: (v: string) => void;
  type?: "text" | "number";
  required?: boolean;
  hint?: string;
  className?: string;
}) {
  const empty = value == null || value === "";
  return (
    <label className={cn("block text-[12px]", className)}>
      <span className="flex items-center gap-1.5 text-muted">
        {label}
        {required && empty && <span className="rounded bg-fail/15 px-1.5 text-[10.5px] text-fail">required</span>}
      </span>
      <input
        type={type}
        step="any"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value)}
        placeholder={hint ?? (empty ? "not in the brief" : undefined)}
        className={cn(
          "mt-1 w-full rounded-lg border bg-black/20 px-2.5 py-1.5 text-[13px] outline-none placeholder:text-faint focus:border-line-strong",
          required && empty ? "border-fail/40" : "border-line",
        )}
      />
    </label>
  );
}

function Lines({ label, value, onChange, hint }: { label: string; value: string[]; onChange: (v: string[]) => void; hint?: string }) {
  const [raw, setRaw] = useState(value.join("\n"));
  return (
    <label className="block text-[12px]">
      <span className="text-muted">{label}</span>
      <textarea
        value={raw}
        rows={Math.max(2, Math.min(6, value.length + 1))}
        onChange={(e) => {
          setRaw(e.target.value);
          onChange(lines(e.target.value));
        }}
        placeholder={hint ?? "one per line; not in the brief"}
        className="mt-1 w-full resize-y rounded-lg border border-line bg-black/20 px-2.5 py-1.5 text-[13px] leading-relaxed outline-none placeholder:text-faint focus:border-line-strong"
      />
    </label>
  );
}

function EditDraft({
  draft,
  setDraft,
  check,
  setCheck,
  setRfp,
}: {
  draft: BriefDraft;
  setDraft: (d: BriefDraft) => void;
  check: IntakeCheck | null;
  setCheck: (c: IntakeCheck) => void;
  setRfp: (r: RfpDoc | null) => void;
}) {
  const [checking, setChecking] = useState(false);
  const first = useRef(true);
  // Re-check after edits (deterministic, no AI call), so "required" and the RFP stay in step with the form.
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    setChecking(true);
    const t = setTimeout(() => {
      api
        .intakeCheck(draft)
        .then((r) => {
          setCheck(r.check);
          setRfp(r.rfp);
        })
        .catch((e) => toast.error("Could not check the brief", { description: (e as Error).message }))
        .finally(() => setChecking(false));
    }, 350);
    return () => clearTimeout(t);
  }, [draft, setCheck, setRfp]);

  const set = <K extends keyof BriefDraft>(k: K, v: BriefDraft[K]) => setDraft({ ...draft, [k]: v });
  const setKpi = (i: number, patch: Partial<DraftKpi>) =>
    setDraft({ ...draft, kpis: draft.kpis.map((k, j) => (j === i ? { ...k, ...patch } : k)) });
  const extras = useMemo(() => draft.kpis.map((k, i) => [k, i] as const).filter(([k]) => k.canonical === "other"), [draft.kpis]);

  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_300px]">
      <div className="space-y-5">
        <section className="card p-5">
          <p className="text-[13px] font-medium">Client</p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <Field label="Client name" value={draft.client} required onChange={(v) => set("client", v || null)} />
            <Field label="Industry" value={draft.sector} onChange={(v) => set("sector", v || null)} />
            <Field label="Region (e.g. GCC)" value={draft.region} onChange={(v) => set("region", v || null)} />
            <Field
              label="Markets (comma-separated)"
              value={draft.markets.join(", ")}
              onChange={(v) => set("markets", v.split(",").map((s) => s.trim()).filter(Boolean))}
            />
          </div>
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-5">
            <Field label="Revenue ($M)" type="number" value={draft.revenue_usd_m} required onChange={(v) => set("revenue_usd_m", num(v))} />
            <Field label="Stores" type="number" value={draft.stores} required onChange={(v) => set("stores", num(v))} />
            <Field label="DCs" type="number" value={draft.distribution_centres} required onChange={(v) => set("distribution_centres", num(v))} />
            <Field label="SKUs" type="number" value={draft.skus} required onChange={(v) => set("skus", num(v))} />
            <Field label="Suppliers" type="number" value={draft.suppliers} required onChange={(v) => set("suppliers", num(v))} />
          </div>
          <label className="mt-3 block text-[12px]">
            <span className="text-muted">Situation</span>
            <textarea
              value={draft.context}
              rows={3}
              onChange={(e) => set("context", e.target.value)}
              className="mt-1 w-full resize-y rounded-lg border border-line bg-black/20 px-2.5 py-1.5 text-[13px] leading-relaxed outline-none focus:border-line-strong"
            />
          </label>
        </section>

        <section className="card p-5">
          <p className="text-[13px] font-medium">KPIs: today → target</p>
          <p className="mt-1 text-[11.5px] text-faint">
            The business-case model works from these eight measures. Money in USD millions, rates in %.
          </p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[440px] text-[13px]">
              <thead>
                <tr className="text-left text-[11px] text-faint">
                  <th className="pb-2 font-normal">Measure</th>
                  <th className="w-28 pb-2 font-normal">Today</th>
                  <th className="w-28 pb-2 font-normal">Target</th>
                </tr>
              </thead>
              <tbody>
                {draft.kpis.slice(0, CANONICAL.length).map((k, i) => (
                  <tr key={k.canonical} className="border-t border-line">
                    <td className="py-1.5 pr-3">
                      {CANONICAL[i].name} <span className="text-faint">({CANONICAL[i].unit})</span>
                    </td>
                    {(["today", "target"] as const).map((f) => (
                      <td key={f} className="py-1.5 pr-2">
                        <input
                          type="number"
                          step="any"
                          aria-label={`${CANONICAL[i].name} ${f}`}
                          value={k[f] ?? ""}
                          onChange={(e) => setKpi(i, { [f]: num(e.target.value) })}
                          placeholder="required"
                          className={cn(
                            "w-full rounded-md border bg-black/20 px-2 py-1 font-mono text-[12.5px] outline-none placeholder:text-fail/60 focus:border-line-strong",
                            k[f] == null ? "border-fail/40" : "border-line",
                          )}
                        />
                      </td>
                    ))}
                  </tr>
                ))}
                {extras.map(([k, i]) => (
                  <tr key={i} className="border-t border-line text-muted">
                    <td className="py-1.5 pr-3">
                      {k.name} <span className="text-faint">({k.unit}, extra)</span>
                    </td>
                    <td className="py-1.5 font-mono">{k.today ?? "–"}</td>
                    <td className="py-1.5 font-mono">{k.target ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="card space-y-3 p-5">
          <p className="text-[13px] font-medium">Scope and constraints</p>
          <Lines label="Statement of work" value={draft.scope} onChange={(v) => set("scope", v)} />
          <div className="grid grid-cols-3 gap-3">
            <Field label="Budget cap ($M)" type="number" value={draft.budget_cap_usd_m} required onChange={(v) => set("budget_cap_usd_m", num(v))} />
            <Field label="Horizon (years)" type="number" value={draft.horizon_years} hint="3 if blank" onChange={(v) => set("horizon_years", num(v))} />
            <Field label="Benefits within (months)" type="number" value={draft.time_to_value_months} onChange={(v) => set("time_to_value_months", num(v))} />
          </div>
          <Lines label="Ruled out by the client" value={draft.exclusions} onChange={(v) => set("exclusions", v)} hint="e.g. No ERP replacement" />
          <Lines label="Other constraints" value={draft.other_constraints} onChange={(v) => set("other_constraints", v)} />
          <Lines label="Deliverables asked for" value={draft.outputs} onChange={(v) => set("outputs", v)} />
        </section>
      </div>

      <aside className="space-y-3 lg:sticky lg:top-6 lg:self-start">
        {check && <Coverage c={check.coverage} />}
        <div className="card p-4 text-[12.5px]">
          <p className="flex items-center gap-2 font-medium">
            {checking ? (
              <LoaderCircle className="size-3.5 animate-spin text-muted" />
            ) : check?.ready ? (
              <Check className="size-3.5 text-pass" />
            ) : (
              <CircleAlert className="size-3.5 text-fail" />
            )}
            {check?.ready ? "Ready to generate" : `${check?.blocking.length ?? 0} item(s) needed`}
          </p>
          {!!check?.blocking.length && (
            <ul className="mt-2 space-y-1 text-fail/90">
              {check.blocking.map((b) => (
                <li key={b}>· {b}</li>
              ))}
            </ul>
          )}
          {!!check?.warnings.length && (
            <>
              <p className="mt-3 flex items-center gap-1.5 text-warn">
                <TriangleAlert className="size-3.5" /> Worth a look
              </p>
              <ul className="mt-1 space-y-1 text-muted">
                {check.warnings.map((w) => (
                  <li key={w}>· {w}</li>
                ))}
              </ul>
            </>
          )}
          {!!check?.missing.length && (
            <>
              <p className="mt-3 text-faint">Not stated in the brief</p>
              <ul className="mt-1 space-y-1 text-faint">
                {check.missing.map((m) => (
                  <li key={m}>· {m}</li>
                ))}
              </ul>
            </>
          )}
          <p className="mt-3 border-t border-line pt-3 text-[11.5px] leading-relaxed text-faint">
            Blank fields are gaps in the brief, not guesses. Fill them from the client, or ask the client before you run.
          </p>
        </div>
      </aside>
    </div>
  );
}

/* ------------------------------------------------------------------ step 3 */

function Generate({ source, rfp, check }: { source: Source; rfp: RfpDoc | null; check: IntakeCheck | null }) {
  const [fresh, setFresh] = useState(false);
  const [review, setReview] = useState(false);
  const { start, busy } = useStartProposal();
  const approval = review ? true : null; // unticked keeps the server default (HORIZON_REQUIRE_APPROVAL)
  const own = source === "own";
  return (
    <div className="card p-6">
      <p className="text-[17px] font-semibold">Generate the proposal{rfp?.client ? ` for ${rfp.client}` : ""}</p>
      <p className="mt-2 text-[13px] leading-relaxed text-muted">
        Research builds the evidence and root causes, Strategy writes the business case and the deck, QA checks every number
        and sends work back until it passes. You can watch every step.
      </p>
      {own && check?.coverage.level !== "strong" && check && <Coverage c={check.coverage} />}
      <dl className="mt-5 grid grid-cols-2 gap-3 text-[13px]">
        <div className="rounded-lg border border-line bg-white/[0.02] p-3">
          <dt className="text-[11px] text-faint">Usually takes</dt>
          <dd className="mt-0.5 font-medium">2 to 5 minutes</dd>
        </div>
        <div className="rounded-lg border border-line bg-white/[0.02] p-3">
          <dt className="text-[11px] text-faint">AI cost</dt>
          <dd className="mt-0.5 font-medium">about $0.15 to $0.40</dd>
        </div>
      </dl>
      {!own && (
        <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-[12.5px] transition hover:bg-white/[0.03]">
          <input type="checkbox" checked={fresh} onChange={(e) => setFresh(e.target.checked)} className="mt-0.5 size-3.5 accent-[#f0663a]" />
          <span>
            <span className="font-medium">Redo every step from scratch</span>
            <span className="block text-faint">
              Otherwise answers already worked out for this brief are reused: ready in seconds, at no cost.
            </span>
          </span>
        </label>
      )}
      <label className="mt-2 flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-[12.5px] transition hover:bg-white/[0.03]">
        <input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} className="mt-0.5 size-3.5 accent-[#f0663a]" />
        <span>
          <span className="font-medium">Require a named reviewer before the deck is released</span>
          <span className="block text-faint">The deck can&apos;t be downloaded until someone approves it. Use it for client work.</span>
        </span>
      </label>
      <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        {!own && (
          <button
            onClick={() => start("replay", approval)}
            disabled={busy != null}
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-line-strong px-4 py-2 text-[13px] text-muted transition hover:bg-white/[0.05] hover:text-fg disabled:opacity-50"
          >
            {busy === "replay" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Zap className="size-3.5" />}
            Instant demo (free)
          </button>
        )}
        <button
          onClick={() => start(fresh ? "refresh" : "live", approval, own ? rfp : null)}
          disabled={busy != null || (own && !rfp)}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink transition hover:bg-white disabled:opacity-50"
        >
          {busy === "live" || busy === "refresh" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Play className="size-3.5 fill-current" />}
          Generate
        </button>
      </div>
    </div>
  );
}
