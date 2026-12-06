"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, Check, LoaderCircle, Wand2 } from "lucide-react";
import { toast } from "sonner";
import { AppShell, useRuns } from "@/components/shell";
import { DiffList } from "@/components/run-view";
import { api, type RequirementDiff } from "@/lib/api";
import { cn, runLabel } from "@/lib/ui";

const PRESETS = [
  "The board has cut the three-year investment cap from $8M to $6M.",
  "We now need on-shelf availability of 95% rather than 97%.",
  "Please keep the deck to 10 slides for the board pack.",
  "Add a private-label expansion workstream and replace the POS system in phase 2.",
];

export default function RevisePage() {
  const router = useRouter();
  const { runs } = useRuns();
  const bases = (runs ?? []).filter((r) => r.status === "succeeded");
  const [baseline, setBaseline] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"preview" | "apply" | null>(null);
  const [diff, setDiff] = useState<RequirementDiff | null>(null);
  const [mode, setMode] = useState<"live" | "replay">("live");
  const base = baseline ?? bases.find((r) => r.kind === "base")?.id ?? null;

  async function preview() {
    setBusy("preview");
    setDiff(null);
    try {
      const r = await api.previewRevision(text, base);
      setDiff(r.diff);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function apply() {
    if (!diff) return;
    setBusy("apply");
    try {
      const run = await api.applyRevision(diff, base, mode);
      toast.success("Revision applied. Re-running the pipeline.");
      router.push(`/runs/${run.id}`);
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(null);
    }
  }

  return (
    <AppShell>
      <div className="mx-auto max-w-3xl px-6 pb-24 pt-14">
        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
          <h1 className="text-3xl font-semibold tracking-tight">Revise a requirement</h1>
          <p className="mt-3 text-[14px] leading-relaxed text-muted">
            Write the client&apos;s change in plain words. A model turns it into a typed change set against the current RFP; you
            confirm it; code applies it and the pipeline re-runs. Anything that conflicts with the scope or hard constraints is
            flagged, never silently applied.
          </p>
        </motion.div>

        <Step n={1} title="Baseline run">
          <div className="flex flex-wrap gap-2">
            {bases.slice(0, 6).map((r) => (
              <button
                key={r.id}
                onClick={() => setBaseline(r.id)}
                className={cn(
                  "rounded-lg border px-3 py-1.5 text-[12px] transition",
                  base === r.id ? "border-brand/60 bg-brand/10 text-fg" : "border-line text-muted hover:bg-white/[0.04]",
                )}
              >
                {runLabel(r.id)} <span className="font-mono text-[10px] text-faint">{r.kind}</span>
              </button>
            ))}
            {!bases.length && <p className="text-[13px] text-muted">No finished run yet. Run the base RFP first.</p>}
          </div>
        </Step>

        <Step n={2} title="What changed?">
          <div className="card p-1 focus-within:border-line-strong">
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={3}
              placeholder="e.g. The board has cut the investment cap to $6M."
              className="w-full resize-none bg-transparent px-3 py-2.5 text-[14px] outline-none placeholder:text-faint"
            />
            <div className="flex items-center justify-between px-2 pb-1.5">
              <div className="flex flex-wrap gap-1.5">
                {PRESETS.map((p) => (
                  <button
                    key={p}
                    onClick={() => setText(p)}
                    className="rounded-full border border-line px-2.5 py-1 text-[11px] text-muted transition hover:border-line-strong hover:text-fg"
                  >
                    {p.length > 42 ? p.slice(0, 40) + "…" : p}
                  </button>
                ))}
              </div>
              <button
                onClick={preview}
                disabled={!text.trim() || busy != null}
                className="ml-2 inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-fg px-3 py-1.5 text-[12px] font-medium text-ink disabled:opacity-40"
              >
                {busy === "preview" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Wand2 className="size-3.5" />}
                Propose change set
              </button>
            </div>
          </div>
        </Step>

        <AnimatePresence>
          {diff && (
            <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
              <Step n={3} title="Confirm the typed change set">
                <div className="card p-5">
                  <p className="text-[15px]">{diff.summary}</p>
                  <DiffList diff={diff} />
                  <div className="mt-5 flex items-center gap-3 border-t border-line pt-4">
                    <div className="flex rounded-lg border border-line p-0.5 text-[12px]">
                      {(["live", "replay"] as const).map((m) => (
                        <button
                          key={m}
                          onClick={() => setMode(m)}
                          className={cn("rounded-md px-2.5 py-1 transition", mode === m ? "bg-white/10 text-fg" : "text-muted")}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                    <button
                      onClick={apply}
                      disabled={busy != null}
                      className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-brand px-4 py-2 text-[13px] font-medium text-white shadow-[0_0_30px_-8px_#f0663a] disabled:opacity-50"
                    >
                      {busy === "apply" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                      Apply and re-run <ArrowRight className="size-3.5" />
                    </button>
                  </div>
                </div>
              </Step>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </AppShell>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <section className="mt-10">
      <p className="mb-3 flex items-center gap-2.5 text-[13px] font-medium">
        <span className="grid size-5 place-items-center rounded-full border border-line-strong font-mono text-[10px] text-muted">{n}</span>
        {title}
      </p>
      {children}
    </section>
  );
}
