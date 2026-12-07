"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, Check, LoaderCircle, MessageSquareText, Play, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { AppShell, proposalTitle, useRuns } from "@/components/shell";
import { DiffList } from "@/components/run-view";
import { api, type RequirementDiff } from "@/lib/api";
import { ago, cn } from "@/lib/ui";

const EXAMPLES = [
  { label: "Budget cut to $6M", text: "The board has cut the three-year investment cap from $8M to $6M." },
  { label: "Lower availability target", text: "We now need on-shelf availability of 95% rather than 97%." },
  { label: "Shorter deck", text: "Please keep the deck to 10 slides for the board pack." },
  { label: "Out-of-scope request", text: "Add a private-label expansion workstream and replace the POS system in phase 2." },
];

export default function RevisePage() {
  return (
    <AppShell>
      <Suspense fallback={<div className="mx-auto mt-14 h-96 max-w-3xl animate-pulse rounded-2xl bg-white/[0.02]" />}>
        <Revise />
      </Suspense>
    </AppShell>
  );
}

function Revise() {
  const router = useRouter();
  const from = useSearchParams().get("from");
  const { runs } = useRuns();
  const bases = (runs ?? []).filter((r) => r.status === "succeeded");
  const [picked, setPicked] = useState<string | null>(from);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"preview" | "live" | null>(null);
  const [diff, setDiff] = useState<RequirementDiff | null>(null);
  const base = picked ?? bases.find((r) => r.kind === "base")?.id ?? null;
  const nothingToApply =
    diff &&
    !diff.constraint_changes?.length &&
    !diff.kpi_changes?.length &&
    !diff.requirement_changes?.length &&
    !Object.keys(diff.deck_changes ?? {}).length;

  async function understand() {
    setBusy("preview");
    setDiff(null);
    try {
      const r = await api.previewRevision(text, base);
      setDiff(r.diff);
    } catch (e) {
      toast.error("Could not read the change", { description: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function apply() {
    if (!diff) return;
    setBusy("live");
    try {
      const run = await api.applyRevision(diff, base, "live");
      toast.success("Updating the proposal", { description: "Only what the change affects is rewritten." });
      router.push(`/runs/${run.id}`);
    } catch (e) {
      toast.error("Could not start the update", { description: (e as Error).message });
      setBusy(null);
    }
  }

  return (
    <div className="mx-auto max-w-3xl px-5 pb-24 pt-10 md:pt-14">
      <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-brand">Client change</p>
        <h1 className="mt-3 text-[28px] font-semibold tracking-tight md:text-[34px]">The client changed something?</h1>
        <p className="mt-3 text-[14px] leading-relaxed text-muted">
          Describe it in your own words. We show you how we understood it before anything changes, then update the proposal and
          show exactly which slides moved. Requests that break the brief&apos;s rules are flagged, never applied.
        </p>
      </motion.div>

      <Step n={1} title="Which proposal is affected?" done={!!base}>
        <div className="grid gap-2">
          {bases.slice(0, 5).map((r) => (
            <button
              key={r.id}
              onClick={() => setPicked(r.id)}
              className={cn(
                "flex items-start gap-3 rounded-xl border p-3 text-left transition",
                base === r.id ? "border-brand/50 bg-brand/[0.06]" : "border-line hover:bg-white/[0.03]",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border",
                  base === r.id ? "border-brand bg-brand" : "border-line-strong",
                )}
              >
                {base === r.id && <Check className="size-2.5 text-[#fff]" />}
              </span>
              <span className="min-w-0">
                <span className="line-clamp-1 text-[13px]">{proposalTitle(r)}</span>
                <span className="mt-0.5 flex gap-2 text-[11px] text-faint">
                  {ago(r.created)}
                  {r.kind === "revised" && <span className="text-strategy">client change</span>}
                  {r.mode === "replay" && <span>demo</span>}
                </span>
              </span>
            </button>
          ))}
          {runs != null && !bases.length && (
            <p className="text-[13px] text-muted">There is no finished proposal yet. Generate one from the home page first.</p>
          )}
        </div>
      </Step>

      <Step n={2} title="What did the client say?" done={!!diff}>
        <div className="card p-1.5 transition focus-within:border-line-strong">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            placeholder="e.g. The board has cut the investment cap to $6M."
            className="w-full resize-none bg-transparent px-3 py-2.5 text-[14px] outline-none placeholder:text-faint"
          />
          <div className="flex flex-col gap-3 border-t border-line px-2 pb-1 pt-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-faint">Try:</span>
              {EXAMPLES.map((p) => (
                <button
                  key={p.label}
                  onClick={() => {
                    setText(p.text);
                    setDiff(null);
                  }}
                  className="rounded-full border border-line px-2.5 py-1 text-[11px] text-muted transition hover:border-line-strong hover:text-fg"
                >
                  {p.label}
                </button>
              ))}
            </div>
            <button
              onClick={understand}
              disabled={!text.trim() || !base || busy != null}
              className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-fg px-3.5 py-2 text-[12.5px] font-medium text-ink transition hover:bg-white disabled:opacity-40"
            >
              {busy === "preview" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Wand2 className="size-3.5" />}
              {busy === "preview" ? "Reading…" : "Check my understanding"}
            </button>
          </div>
        </div>
      </Step>

      <AnimatePresence>
        {diff && (
          <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
            <Step n={3} title="Is this what you meant?" done={false}>
              <div className="card p-5">
                <p className="flex items-start gap-2.5 text-[15px] leading-snug">
                  <MessageSquareText className="mt-0.5 size-4 shrink-0 text-strategy" />
                  {diff.summary}
                </p>
                <DiffList diff={diff} />
                {nothingToApply ? (
                  <p className="mt-5 border-t border-line pt-4 text-[13px] text-warn">
                    Nothing here can be applied: everything requested is outside the brief&apos;s scope. Rephrase the change or pick
                    another one.
                  </p>
                ) : (
                  <div className="mt-5 flex flex-col gap-3 border-t border-line pt-4 sm:flex-row sm:items-center">
                    <p className="text-[12px] leading-relaxed text-faint sm:flex-1">
                      Not right? Edit the text above and check again. Updating takes about two minutes and costs about $0.20; unchanged parts are reused.
                    </p>
                    <button
                      onClick={apply}
                      disabled={busy != null}
                      className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-brand px-4 py-2 text-[13px] font-medium text-[#fff] shadow-[0_0_30px_-8px_#f0663a] transition hover:brightness-110 disabled:opacity-50"
                    >
                      {busy === "live" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Play className="size-3.5 fill-current" />}
                      Yes, update the proposal <ArrowRight className="size-3.5" />
                    </button>
                  </div>
                )}
              </div>
            </Step>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function Step({ n, title, done, children }: { n: number; title: string; done: boolean; children: React.ReactNode }) {
  return (
    <section className="mt-10">
      <p className="mb-3 flex items-center gap-2.5 text-[14px] font-medium">
        <span
          className={cn(
            "grid size-6 place-items-center rounded-full border font-mono text-[11px] transition",
            done ? "border-pass/40 bg-pass/10 text-pass" : "border-line-strong text-muted",
          )}
        >
          {done ? <Check className="size-3" /> : n}
        </span>
        {title}
      </p>
      {children}
    </section>
  );
}
