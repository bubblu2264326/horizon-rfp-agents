"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Scale, ShieldCheck, Sparkles, X } from "lucide-react";
import type { Gate, GateInfo, Issue } from "@/lib/api";
import { cn } from "@/lib/ui";

/** The catalogue entry for a gate id; "G14-pyramid" matches "G14-*". */
export function gateInfo(catalogue: GateInfo[] | undefined, gate: string) {
  return catalogue?.find((c) => c.gate === gate || (c.gate.endsWith("*") && gate.startsWith(c.gate.slice(0, -1))));
}

export function GateBoard({
  rounds,
  catalogue,
}: {
  rounds: { round: number; gates: Gate[]; issues: Issue[] }[];
  catalogue?: GateInfo[];
}) {
  const [sel, setSel] = useState<string | null>(null);
  if (!rounds.length)
    return (
      <p className="py-6 text-center text-sm text-muted">Gates run after the first draft of the deck is written.</p>
    );
  const names = rounds[0].gates.map((g) => g.gate);
  const selected = sel ? rounds[rounds.length - 1].gates.find((g) => g.gate === sel) : null;
  const selectedInfo = selected ? gateInfo(catalogue, selected.gate) : undefined;
  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full border-separate border-spacing-y-1 text-[12px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="px-2 font-normal">Gate</th>
              {rounds.map((r) => (
                <th key={r.round} className="w-24 px-2 text-center font-normal">
                  Round {r.round}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {names.map((name, i) => {
              const g0 = rounds[0].gates[i];
              return (
                <tr
                  key={name}
                  onClick={() => setSel(sel === name ? null : name)}
                  className={cn("cursor-pointer transition-colors hover:bg-white/[0.03]", sel === name && "bg-white/[0.04]")}
                >
                  <td className="rounded-l-md px-2 py-1.5">
                    <span className="flex items-center gap-2">
                      {(gateInfo(catalogue, name)?.kind ?? g0.kind) !== "code" || name.startsWith("G11") || name === "G8" ? (
                        <Sparkles className="size-3.5 text-strategy" />
                      ) : (
                        <ShieldCheck className="size-3.5 text-research" />
                      )}
                      <span className="font-mono text-faint">{name}</span>
                      <span className="text-fg/90">{g0.name}</span>
                      {!g0.blocking && <span className="rounded bg-white/5 px-1 text-[10px] text-faint">advisory</span>}
                    </span>
                  </td>
                  {rounds.map((r, ri) => {
                    const g = r.gates.find((x) => x.gate === name);
                    return (
                      <td key={r.round} className="px-2 text-center last:rounded-r-md">
                        {g && <Chip passed={g.passed} blocking={g.blocking} delay={ri * 0.1 + i * 0.03} />}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <AnimatePresence mode="wait">
        {selected && (
          <motion.div
            key={selected.gate}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            className="mt-3 rounded-lg border border-line bg-black/20 p-3 text-[12px]"
          >
            {selectedInfo && <p className="mb-1.5 text-fg/85">Checks: {selectedInfo.checks}</p>}
            <p className="text-muted">{selected.details || "No details."}</p>
            {!!selected.issues?.length && (
              <ul className="mt-2 space-y-1">
                {selected.issues.slice(0, 8).map((x, k) => (
                  <li key={k} className="text-fg/80">
                    <span className="mr-2 font-mono text-faint">{x.slide_id}</span>
                    {x.problem}
                  </li>
                ))}
              </ul>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function Chip({ passed, blocking, delay }: { passed: boolean; blocking: boolean; delay: number }) {
  return (
    <motion.span
      initial={{ scale: 0.6, opacity: 0 }}
      animate={{ scale: 1, opacity: 1 }}
      transition={{ type: "spring", stiffness: 400, damping: 22, delay }}
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px]",
        passed ? "bg-pass/10 text-pass" : blocking ? "bg-fail/10 text-fail" : "bg-warn/10 text-warn",
      )}
    >
      {passed ? <Check className="size-3" /> : <X className="size-3" />}
      {passed ? "pass" : "fail"}
    </motion.span>
  );
}

const SEV: Record<Issue["severity"], string> = {
  blocker: "bg-fail/15 text-fail",
  major: "bg-warn/15 text-warn",
  minor: "bg-white/5 text-muted",
};

export function Critique({
  persona,
  data,
}: {
  persona: "partner" | "ceo";
  data: { verdict: string; reasoning?: string; checks: { check: string; passed: boolean; note: string }[]; issues: Issue[] };
}) {
  const passed = data.checks.filter((c) => c.passed).length;
  return (
    <div className="card p-4">
      <div className="flex items-center gap-2">
        <Scale className="size-4 text-qa" />
        <p className="text-sm font-medium">{persona === "partner" ? "Engagement Partner" : "Client CEO"}</p>
        <span
          className={cn(
            "ml-auto rounded-full px-2 py-0.5 font-mono text-[10px]",
            data.verdict === "PASS" ? "bg-pass/10 text-pass" : "bg-warn/10 text-warn",
          )}
        >
          {data.verdict}
        </span>
      </div>
      <p className="mt-1 text-[12px] text-muted">
        {passed}/{data.checks.length} checklist items passed
      </p>
      <ul className="mt-3 space-y-1.5">
        {data.checks.map((c, i) => (
          <li key={i} className="flex gap-2 text-[12px]">
            {c.passed ? <Check className="mt-0.5 size-3.5 shrink-0 text-pass" /> : <X className="mt-0.5 size-3.5 shrink-0 text-fail" />}
            <span className={c.passed ? "text-muted" : "text-fg"}>{c.check}</span>
          </li>
        ))}
      </ul>
      {data.issues.length > 0 && (
        <div className="mt-4 space-y-2 border-t border-line pt-3">
          {data.issues.map((i, k) => (
            <div key={k} className="text-[12px] leading-relaxed">
              <span className={cn("mr-2 rounded px-1.5 py-0.5 font-mono text-[10px]", SEV[i.severity])}>{i.severity}</span>
              <span className="mr-2 font-mono text-faint">{i.slide_id}</span>
              <span className="text-fg/85">{i.problem}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
