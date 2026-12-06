"use client";

import { useState } from "react";
import { LayoutGroup, motion } from "motion/react";
import { AppShell } from "@/components/shell";
import { GraphExplorer, KbSearch, KbStatsStrip, KbUnavailable, MethodLibrary, useGraph } from "@/components/knowledge";
import { cn } from "@/lib/ui";

type Tab = "search" | "graph" | "methods";

const TABS: { key: Tab; label: string; intro: string }[] = [
  {
    key: "search",
    label: "Search the evidence",
    intro: "Every source the agents may cite, searchable. The highlighted text is the exact quote a slide relies on.",
  },
  {
    key: "graph",
    label: "How it connects",
    intro:
      "How the latest proposal hangs together: requirements, targets, evidence, levers, numbers and slides. Pick any item to see what it rests on and what a change would ripple into.",
  },
  {
    key: "methods",
    label: "Method library",
    intro: "The consulting methods behind the reviews, the rules each one adds, and the real-world cases targets are judged against.",
  },
];

export default function KnowledgePage() {
  const [tab, setTab] = useState<Tab>("search");
  const graph = useGraph();
  const t = TABS.find((x) => x.key === tab)!;
  return (
    <AppShell>
      <div className="mx-auto max-w-[1280px] px-5 pb-24 pt-8 md:px-10">
        <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-faint">Knowledge</p>
        <h1 className="mt-2 text-[26px] font-semibold tracking-tight md:text-[30px]">What the agents know, and why</h1>
        <div className="mt-5">
          <KbStatsStrip graph={graph.state === "ok" ? graph.data : null} />
        </div>
        <LayoutGroup>
          <div className="mt-7 flex gap-1 overflow-x-auto border-b border-line [scrollbar-width:none]">
            {TABS.map((x) => (
              <button
                key={x.key}
                onClick={() => setTab(x.key)}
                className={cn("relative shrink-0 px-3.5 pb-2.5 pt-1 text-[13px] transition-colors", tab === x.key ? "text-fg" : "text-muted hover:text-fg")}
              >
                {x.label}
                {tab === x.key && <motion.span layoutId="kb-tab" className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-brand" />}
              </button>
            ))}
          </div>
        </LayoutGroup>
        <p className="mb-5 mt-5 max-w-3xl text-[13px] leading-relaxed text-muted">{t.intro}</p>
        {tab === "search" && <KbSearch />}
        {tab === "graph" &&
          (graph.state === "loading" ? (
            <div className="card h-96 animate-pulse" />
          ) : graph.state === "error" ? (
            <KbUnavailable what="knowledge graph" message={graph.message} />
          ) : graph.data.nodes.length === 0 ? (
            <KbUnavailable what="knowledge graph (no finished proposal yet)" />
          ) : (
            <GraphExplorer g={graph.data} />
          ))}
        {tab === "methods" && <MethodLibrary />}
      </div>
    </AppShell>
  );
}
