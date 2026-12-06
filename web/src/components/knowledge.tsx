"use client";

import { useEffect, useMemo, useState } from "react";
import { motion } from "motion/react";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookMarked,
  Bot,
  CircleAlert,
  Code2,
  Database,
  LoaderCircle,
  Search,
  ShieldCheck,
  User,
  Waypoints,
} from "lucide-react";
import {
  ApiError,
  kb,
  type KbCase,
  type KbHit,
  type KbMethod,
  type KbStats,
  type KgEvidence,
  type KgImpact,
  type KgNode,
  type KnowledgeGraph,
} from "@/lib/api";
import { cn } from "@/lib/ui";

/* ------------------------------------------------------------------ shared */

export const NODE_TYPE: Record<string, string> = {
  rfp: "Client brief",
  requirement: "Requirement",
  kpi: "Client target",
  constraint: "Hard rule",
  benchmark: "Benchmark range",
  evidence: "Evidence",
  source: "Source document",
  assumption: "Assumption",
  bc_lever: "Business-case lever",
  cost: "Cost line",
  business_case: "Business case",
  fact: "Number on a slide",
  branch: "Issue-tree branch",
  root_cause: "Root cause",
  workstream: "Workstream",
  lever: "Lever",
  claim: "Claim",
  slide: "Slide",
  table: "Client table",
  column: "Column",
};
const PLURAL: Record<string, string> = {
  evidence: "Evidence items",
  fact: "Numbers on slides",
  business_case: "Business cases",
  branch: "Issue-tree branches",
};
const typeName = (t: string, n = 1) => {
  if (n !== 1 && PLURAL[t]) return PLURAL[t];
  const s = NODE_TYPE[t] ?? t.replace(/_/g, " ");
  return n === 1 ? s : s.endsWith("s") ? s : `${s}s`;
};

/** Edge types as a verb, read source -> target. */
const VERB: Record<string, string> = {
  specifies: "sets a target for",
  assessed_against: "is judged against",
  derived_from: "comes from",
  quoted_from: "is quoted from",
  part_of: "is part of",
  uses: "uses",
  constrained_by: "is limited by",
  includes: "includes",
  answers: "answers",
  explains: "explains",
  moves: "moves",
  feeds: "feeds",
  contains: "contains",
  supported_by: "is supported by",
  states: "is about",
  cites: "cites",
  shows: "shows",
};
const verb = (t: string) => VERB[t] ?? t.replace(/_/g, " ");

const GRADE: Record<string, string> = {
  A: "bg-pass/10 text-pass border-pass/25",
  B: "bg-research/10 text-research border-research/25",
  C: "bg-warn/10 text-warn border-warn/25",
  D: "bg-fail/10 text-fail border-fail/25",
};

export function Grade({ g }: { g?: string | null }) {
  if (!g) return null;
  return (
    <span
      title="Source reliability: A strongest (audited, peer-reviewed), D weakest (vendor claim)"
      className={cn("rounded border px-1.5 py-px font-mono text-[10.5px]", GRADE[g] ?? "border-line text-muted")}
    >
      {g}
    </span>
  );
}

type Load<T> = { state: "loading" } | { state: "ok"; data: T } | { state: "error"; unavailable: boolean; message: string };

function useLoad<T>(fn: () => Promise<T>, deps: unknown[]): Load<T> {
  const key = JSON.stringify(deps);
  // Results are tagged with the deps they were loaded for, so a change of deps reads as "loading" without a reset.
  const [s, set] = useState<{ key: string; v: Load<T> } | null>(null);
  useEffect(() => {
    let live = true;
    fn().then(
      (data) => live && set({ key, v: { state: "ok", data } }),
      (e: unknown) =>
        live &&
        set({
          key,
          v: {
            state: "error",
            unavailable: !(e instanceof ApiError) || e.status >= 500,
            message: e instanceof ApiError ? e.detail : (e as Error).message,
          },
        }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return s && s.key === key ? s.v : { state: "loading" };
}

/** The index or graph isn't there (not built yet, or the engine is down): say so plainly. */
export function KbUnavailable({ what, message }: { what: string; message?: string }) {
  return (
    <div className="card flex items-start gap-3 p-5 text-[13px]">
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-warn" />
      <div>
        <p className="font-medium">The {what} isn&apos;t available right now.</p>
        <p className="mt-1 text-muted">
          The knowledge index may not be built on this server yet. An engineer builds it once with{" "}
          <code className="rounded bg-white/5 px-1 font-mono text-[12px]">horizon kb ingest</code> (a few minutes); this page
          works as soon as it exists.
        </p>
        {message && <p className="mt-2 font-mono text-[11.5px] text-faint">{message.slice(0, 200)}</p>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ stats */

export function KbStatsStrip({ graph }: { graph?: KnowledgeGraph | null }) {
  const s = useLoad<KbStats>(() => kb.stats(), []);
  if (s.state !== "ok") return null;
  const docs = Object.values(s.data.documents).reduce((a, b) => a + b, 0);
  const items = [
    [docs.toLocaleString(), "source documents"],
    [s.data.chunks.toLocaleString(), "searchable passages"],
    ...(graph ? [[graph.stats.nodes.toLocaleString(), "linked facts"] as const, [graph.stats.edges.toLocaleString(), "links"] as const] : []),
  ];
  return (
    <dl className="flex flex-wrap gap-x-8 gap-y-3">
      {items.map(([v, k]) => (
        <div key={k}>
          <dd className="font-mono text-[20px]">{v}</dd>
          <dt className="text-[11.5px] text-faint">{k}</dt>
        </div>
      ))}
      <div className="self-end text-[11px] text-faint" title={`${s.data.backend} · ${s.data.embed_model}`}>
        Searched on this server: no text leaves it.
      </div>
    </dl>
  );
}

/* ------------------------------------------------------------------ search */

const SOURCE_TYPES = ["academic", "industry_body", "government", "company", "analyst", "media", "vendor"];

export function KbSearch() {
  const [q, setQ] = useState("");
  const [grade, setGrade] = useState("");
  const [type, setType] = useState("");
  const [geo, setGeo] = useState("");
  const [year, setYear] = useState("");
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ q: string; hits: KbHit[] } | null>(null);
  const [err, setErr] = useState<{ unavailable: boolean; message: string } | null>(null);

  async function run(query = q) {
    if (query.trim().length < 2) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await kb.search({
        q: query.trim(),
        k: 10,
        min_reliability: grade || undefined,
        source_type: type || undefined,
        geography: geo.trim() || undefined,
        year_min: year ? Number(year) : undefined,
        topic: topic.trim() || undefined,
      });
      setRes({ q: query.trim(), hits: r.hits });
    } catch (e) {
      setErr({
        unavailable: !(e instanceof ApiError) || e.status >= 500,
        message: e instanceof ApiError ? e.detail : (e as Error).message,
      });
    } finally {
      setBusy(false);
    }
  }

  const select = "rounded-lg border border-line bg-ink/60 px-2.5 py-1.5 text-[12px] text-muted outline-none focus:border-line-strong";
  return (
    <div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          run();
        }}
        className="card p-4"
      >
        <div className="flex gap-2">
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-faint" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Ask the evidence, e.g. how much can on-shelf availability improve?"
              className="w-full rounded-lg border border-line-strong bg-ink/60 py-2.5 pl-9 pr-3 text-[13.5px] outline-none placeholder:text-faint focus:border-brand/50"
            />
          </div>
          <button
            disabled={busy || q.trim().length < 2}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-fg px-4 text-[13px] font-medium text-ink transition hover:bg-white disabled:opacity-40"
          >
            {busy ? <LoaderCircle className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
            <span className="hidden sm:inline">Search</span>
          </button>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <select value={grade} onChange={(e) => setGrade(e.target.value)} className={select} aria-label="Minimum reliability">
            <option value="">Any reliability</option>
            <option value="A">A only</option>
            <option value="B">B or better</option>
            <option value="C">C or better</option>
          </select>
          <select value={type} onChange={(e) => setType(e.target.value)} className={select} aria-label="Source type">
            <option value="">Any source type</option>
            {SOURCE_TYPES.map((t) => (
              <option key={t} value={t}>
                {t.replace(/_/g, " ")}
              </option>
            ))}
          </select>
          <input value={geo} onChange={(e) => setGeo(e.target.value)} placeholder="Geography (e.g. GCC, UK)" className={cn(select, "w-40")} />
          <input value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="Topic (e.g. waste)" className={cn(select, "w-32")} />
          <select value={year} onChange={(e) => setYear(e.target.value)} className={select} aria-label="Published since">
            <option value="">Any year</option>
            {[2025, 2023, 2020, 2015].map((y) => (
              <option key={y} value={y}>
                {y} or later
              </option>
            ))}
          </select>
        </div>
      </form>

      {err && (
        <div className="mt-4">
          {err.unavailable ? (
            <KbUnavailable what="evidence search" message={err.message} />
          ) : (
            <p className="text-[12.5px] text-fail">{err.message}</p>
          )}
        </div>
      )}
      {res && !err && (
        <div className="mt-5 space-y-3">
          <p className="text-[12px] text-faint">
            {res.hits.length ? `${res.hits.length} passages for “${res.q}”, best first` : `Nothing found for “${res.q}” with these filters.`}
          </p>
          {res.hits.map((h, i) => (
            <HitCard key={h.chunk_id} h={h} i={i} />
          ))}
        </div>
      )}
      {!res && !err && (
        <div className="mt-4 flex flex-wrap gap-1.5">
          {["on-shelf availability improvement", "food waste reduction grocery", "forecast accuracy WAPE", "GCC grocery margins"].map((ex) => (
            <button
              key={ex}
              onClick={() => {
                setQ(ex);
                run(ex);
              }}
              className="rounded-full border border-line px-3 py-1 text-[12px] text-muted transition hover:bg-white/[0.04] hover:text-fg"
            >
              {ex}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** A window of the passage around the cited quote, with the quote highlighted. */
function Snippet({ h }: { h: KbHit }) {
  const span = h.quote_spans[0];
  const text = h.text;
  if (!span) {
    const t = text.length > 420 ? `${text.slice(0, 420)}…` : text;
    return <p className="whitespace-pre-line text-[12.5px] leading-relaxed text-muted">{t}</p>;
  }
  const a = Math.max(0, span.start - h.start);
  const b = Math.min(text.length, span.end - h.start);
  const from = Math.max(0, a - 180);
  const to = Math.min(text.length, b + 180);
  return (
    <p className="whitespace-pre-line text-[12.5px] leading-relaxed text-muted">
      {from > 0 && "…"}
      {text.slice(from, a)}
      <mark className="rounded bg-brand/20 px-0.5 text-fg" title={`Evidence ${span.evidence_id}: the exact quote the deck cites`}>
        {text.slice(a, b)}
      </mark>
      {text.slice(b, to)}
      {to < text.length && "…"}
    </p>
  );
}

function HitCard({ h, i }: { h: KbHit; i: number }) {
  const m = h.meta;
  return (
    <motion.article
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: i * 0.03 }}
      className="card p-4"
    >
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
        <p className="min-w-0 flex-1 text-[14px] font-medium leading-snug">{m.title}</p>
        <Grade g={m.reliability} />
      </div>
      <p className="mt-1 text-[11.5px] text-faint">
        {[m.publisher, m.year, m.geography, m.source_type?.replace(/_/g, " ")].filter(Boolean).join(" · ")}
      </p>
      <div className="mt-2.5">
        <Snippet h={h} />
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
        {h.quote_spans.length > 0 && (
          <span className="rounded-full bg-brand/10 px-2 py-0.5 text-brand">quoted in the deck as {h.quote_spans.map((s) => s.evidence_id).join(", ")}</span>
        )}
        {(m.topics ?? []).map((t) => (
          <span key={t} className="rounded-full border border-line px-2 py-0.5 text-muted">
            {t}
          </span>
        ))}
        {m.url && (
          <a href={m.url} target="_blank" rel="noreferrer" className="ml-auto inline-flex items-center gap-1 text-muted hover:text-fg">
            Source <ArrowUpRight className="size-3" />
          </a>
        )}
      </div>
    </motion.article>
  );
}

/* ------------------------------------------------------------------ graph explorer */

const START_TYPES = ["requirement", "slide", "lever", "kpi", "evidence", "root_cause", "bc_lever", "constraint"];

/**
 * The knowledge graph one node at a time: pick a starting point, see what it links to and what links to it, and walk.
 * Never draws all 500 nodes at once.
 */
export function GraphExplorer({ g, run = "latest" }: { g: KnowledgeGraph; run?: string }) {
  const [type, setType] = useState("requirement");
  const [filter, setFilter] = useState("");
  const [trail, setTrail] = useState<string[]>([]);
  const byId = useMemo(() => new Map(g.nodes.map((n) => [n.id, n])), [g]);
  const focus = trail.length ? byId.get(trail[trail.length - 1]) : undefined;
  const list = useMemo(
    () =>
      g.nodes
        .filter((n) => n.type === type && (!filter || `${n.id} ${n.label}`.toLowerCase().includes(filter.toLowerCase())))
        .slice(0, 80),
    [g, type, filter],
  );
  const go = (id: string) => setTrail((t) => [...t, id]);
  const types = START_TYPES.filter((t) => g.stats.node_types[t]);

  return (
    <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]">
      <aside className="card flex max-h-[640px] min-w-0 flex-col p-3">
        <p className="px-1 text-[11px] text-faint">Start from</p>
        <div className="mt-2 flex flex-wrap gap-1">
          {types.map((t) => (
            <button
              key={t}
              onClick={() => setType(t)}
              className={cn(
                "rounded-full border px-2 py-0.5 text-[11.5px] transition",
                type === t ? "border-line-strong bg-white/[0.07] text-fg" : "border-line text-muted hover:text-fg",
              )}
            >
              {typeName(t, 2)} <span className="font-mono text-faint">{g.stats.node_types[t]}</span>
            </button>
          ))}
        </div>
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder={`Filter ${typeName(type, 2).toLowerCase()}`}
          className="mt-3 rounded-lg border border-line bg-ink/60 px-2.5 py-1.5 text-[12px] outline-none placeholder:text-faint focus:border-line-strong"
        />
        <ul className="mt-2 min-h-0 flex-1 space-y-0.5 overflow-y-auto">
          {list.map((n) => (
            <li key={n.id}>
              <button
                onClick={() => setTrail([n.id])}
                className={cn(
                  "w-full rounded-md px-2 py-1.5 text-left text-[12px] leading-snug transition",
                  trail[0] === n.id ? "bg-white/[0.07] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
                )}
              >
                <span className="mr-1.5 font-mono text-[10.5px] text-faint">{shortId(n.id)}</span>
                <span className="line-clamp-2">{n.label}</span>
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <div className="min-w-0">
        {!focus ? (
          <div className="card grid h-full min-h-60 place-items-center p-8 text-center">
            <div className="max-w-sm">
              <Waypoints className="mx-auto size-6 text-faint" />
              <p className="mt-3 text-[14px]">Pick a starting point</p>
              <p className="mt-1 text-[12.5px] text-muted">
                Choose a requirement, slide or lever on the left. You&apos;ll see what it rests on and what it feeds, and can follow
                any link.
              </p>
            </div>
          </div>
        ) : (
          <NodeView key={focus.id} g={g} node={focus} byId={byId} onGo={go} run={run} trail={trail} onBack={() => setTrail((t) => t.slice(0, -1))} />
        )}
      </div>
    </div>
  );
}

const shortId = (id: string) => id.replace(/^[a-z_]+:/, "");

function NodeView({
  g,
  node,
  byId,
  onGo,
  onBack,
  trail,
  run,
}: {
  g: KnowledgeGraph;
  node: KgNode;
  byId: Map<string, KgNode>;
  onGo: (id: string) => void;
  onBack: () => void;
  trail: string[];
  run: string;
}) {
  const groups = useMemo(() => {
    const out: Record<string, KgNode[]> = {};
    const inc: Record<string, KgNode[]> = {};
    for (const e of g.edges) {
      if (e.source === node.id) (out[e.type] ??= []).push(byId.get(e.target)!);
      else if (e.target === node.id) (inc[e.type] ??= []).push(byId.get(e.source)!);
    }
    return { out, inc };
  }, [g, node.id, byId]);
  const props = Object.entries(node.props).filter(([, v]) => v != null && typeof v !== "object" && String(v).length < 200);

  return (
    <div className="space-y-4">
      <section className="card p-5">
        <div className="flex items-center gap-2 text-[11.5px]">
          {trail.length > 1 && (
            <button onClick={onBack} className="inline-flex items-center gap-1 text-muted hover:text-fg">
              <ArrowLeft className="size-3.5" /> Back
            </button>
          )}
          <span className="rounded-full bg-white/5 px-2 py-0.5 text-muted">{typeName(node.type)}</span>
          <span className="font-mono text-faint">{shortId(node.id)}</span>
          {typeof node.props.reliability === "string" && <Grade g={node.props.reliability} />}
        </div>
        <p className="mt-2 text-[16px] font-medium leading-snug">{node.label}</p>
        {typeof node.props.quote === "string" && (
          <p className="mt-2 border-l-2 border-brand pl-3 text-[12.5px] italic text-muted">“{node.props.quote}”</p>
        )}
        {props.length > 0 && (
          <dl className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11.5px]">
            {props
              .filter(([k]) => !["quote", "url"].includes(k))
              .slice(0, 8)
              .map(([k, v]) => (
                <div key={k}>
                  <dt className="inline text-faint">{k.replace(/_/g, " ")}: </dt>
                  <dd className="inline text-muted">{String(v)}</dd>
                </div>
              ))}
          </dl>
        )}
      </section>

      <WhyBelieve node={node} byId={byId} onGo={onGo} run={run} />

      <div className="grid gap-4 md:grid-cols-2">
        <LinkGroups title="It links to" groups={groups.out} onGo={onGo} phrase={(t) => `${typeName(node.type)} ${verb(t)}`} />
        <LinkGroups title="Linked from" groups={groups.inc} onGo={onGo} phrase={(t, n) => `${typeName(n.type, 2)} that ${verb(t)} it`} />
      </div>
    </div>
  );
}

function LinkGroups({
  title,
  groups,
  onGo,
  phrase,
}: {
  title: string;
  groups: Record<string, KgNode[]>;
  onGo: (id: string) => void;
  phrase: (edgeType: string, first: KgNode) => string;
}) {
  const [all, setAll] = useState<string | null>(null);
  const entries = Object.entries(groups);
  return (
    <section className="card min-w-0 p-4">
      <p className="text-[12px] font-medium text-muted">{title}</p>
      {entries.length === 0 && <p className="mt-2 text-[12px] text-faint">Nothing.</p>}
      <div className="mt-2 space-y-3">
        {entries.map(([t, nodes]) => {
          const shown = all === t ? nodes : nodes.slice(0, 6);
          return (
            <div key={t}>
              <p className="text-[11px] text-faint">
                {phrase(t, nodes[0])} <span className="font-mono">({nodes.length})</span>
              </p>
              <ul className="mt-1 space-y-0.5">
                {shown.map((n) => (
                  <li key={n.id}>
                    <button
                      onClick={() => onGo(n.id)}
                      className="group flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-[12px] hover:bg-white/[0.04]"
                    >
                      <span className="shrink-0 font-mono text-[10.5px] text-faint">{shortId(n.id)}</span>
                      <span className="line-clamp-1 text-fg/85">{n.label}</span>
                      <ArrowRight className="ml-auto mt-0.5 size-3 shrink-0 text-faint opacity-0 group-hover:opacity-100" />
                    </button>
                  </li>
                ))}
              </ul>
              {nodes.length > 6 && all !== t && (
                <button onClick={() => setAll(t)} className="ml-1.5 mt-0.5 text-[11px] text-muted hover:text-fg">
                  Show all {nodes.length}
                </button>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

/** "Why should I believe this?" and "What changes if this changes?" for one node. */
export function WhyBelieve({
  node,
  byId,
  onGo,
  run = "latest",
}: {
  node: KgNode;
  byId?: Map<string, KgNode>;
  onGo?: (id: string) => void;
  run?: string;
}) {
  const ev = useLoad<KgEvidence>(() => kb.evidence(node.id, run), [node.id, run]);
  const im = useLoad<KgImpact>(() => kb.impact(node.id, run), [node.id, run]);
  const evidence = ev.state === "ok" ? ev.data.evidence.filter((e) => e.type === "evidence") : [];
  const grades = evidence.reduce<Record<string, number>>((a, e) => {
    const g = String(e.props.reliability ?? "?");
    a[g] = (a[g] ?? 0) + 1;
    return a;
  }, {});
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <section className="card min-w-0 p-4">
        <p className="flex items-center gap-2 text-[13.5px] font-medium">
          <ShieldCheck className="size-4 text-pass" /> Why should I believe this?
        </p>
        {ev.state === "loading" && <div className="mt-3 h-20 animate-pulse rounded-lg bg-white/[0.03]" />}
        {ev.state === "error" && <p className="mt-2 text-[12px] text-faint">Evidence trail not available ({ev.message}).</p>}
        {ev.state === "ok" &&
          (evidence.length === 0 ? (
            <p className="mt-2 text-[12.5px] text-muted">
              Nothing in the evidence pack sits behind this directly. It rests on the client&apos;s brief or the calculations.
            </p>
          ) : (
            <>
              <p className="mt-1 text-[12px] text-muted">
                Rests on {evidence.length} evidence item{evidence.length === 1 ? "" : "s"}:{" "}
                {Object.entries(grades)
                  .sort()
                  .map(([g, n]) => `${n} graded ${g}`)
                  .join(", ")}
                .
              </p>
              <ul className="mt-3 max-h-80 space-y-2 overflow-y-auto pr-1">
                {evidence.slice(0, 12).map((e) => (
                  <li key={e.id} className="rounded-lg border border-line p-2.5 text-[12px]">
                    <div className="flex items-start gap-2">
                      <Grade g={String(e.props.reliability ?? "")} />
                      <button
                        disabled={!onGo}
                        onClick={() => onGo?.(e.id)}
                        className="min-w-0 text-left leading-snug text-fg/90 enabled:hover:underline"
                      >
                        {e.label}
                      </button>
                    </div>
                    <p className="mt-1 text-[11px] text-faint">
                      {[shortId(e.id), e.props.publisher, e.props.year, e.props.geography].filter(Boolean).join(" · ")}
                      {e.depth > 1 && ` · ${e.depth} steps away`}
                    </p>
                  </li>
                ))}
              </ul>
            </>
          ))}
      </section>
      <section className="card min-w-0 p-4">
        <p className="flex items-center gap-2 text-[13.5px] font-medium">
          <Waypoints className="size-4 text-strategy" /> If this changed, what would move?
        </p>
        {im.state === "loading" && <div className="mt-3 h-20 animate-pulse rounded-lg bg-white/[0.03]" />}
        {im.state === "error" && <p className="mt-2 text-[12px] text-faint">Impact not available ({im.message}).</p>}
        {im.state === "ok" &&
          (im.data.affected_count === 0 ? (
            <p className="mt-2 text-[12.5px] text-muted">Nothing else depends on it: a change here stays here.</p>
          ) : (
            <>
              <p className="mt-1 text-[12px] text-muted">
                {im.data.affected_count} linked item{im.data.affected_count === 1 ? "" : "s"} would need a second look
                {im.data.slides_to_revise.length ? `, including ${im.data.slides_to_revise.length} slide${im.data.slides_to_revise.length === 1 ? "" : "s"}` : ""}.
              </p>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {Object.entries(im.data.by_type)
                  .sort((a, b) => b[1].length - a[1].length)
                  .map(([t, ids]) => (
                    <span key={t} className="rounded-full border border-line px-2 py-0.5 text-[11.5px] text-muted">
                      {ids.length} {typeName(t, ids.length).toLowerCase()}
                    </span>
                  ))}
              </div>
              {im.data.slides_to_revise.length > 0 && (
                <ul className="mt-3 space-y-1">
                  {im.data.slides_to_revise.slice(0, 10).map((id) => (
                    <li key={id}>
                      <button
                        disabled={!onGo}
                        onClick={() => onGo?.(id)}
                        className="flex w-full gap-2 text-left text-[12px] enabled:hover:underline"
                      >
                        <span className="shrink-0 font-mono text-[10.5px] text-faint">{shortId(id)}</span>
                        <span className="line-clamp-1 text-fg/85">{byId?.get(id)?.label ?? id}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          ))}
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ method library */

const CHECK: Record<string, { label: string; icon: typeof Code2; cls: string; tip: string }> = {
  code: { label: "code", icon: Code2, cls: "text-research", tip: "Checked by code on every deck" },
  llm: { label: "AI", icon: Bot, cls: "text-strategy", tip: "Judged by an AI reviewer" },
  human: { label: "human", icon: User, cls: "text-qa", tip: "Left to a person: software can't judge it" },
};

export function MethodLibrary() {
  const s = useLoad(() => kb.methods(), []);
  const [check, setCheck] = useState<string>("");
  const [open, setOpen] = useState<string | null>(null);
  if (s.state === "loading") return <div className="card h-64 animate-pulse" />;
  if (s.state === "error") return <KbUnavailable what="method library" message={s.message} />;
  const { methods, cases } = s.data;
  const rules = methods.flatMap((m) => m.rules);
  const count = (c: string) => rules.filter((r) => r.check === c).length;
  const verified = rules.filter((r) => r.verified).length;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="max-w-2xl text-[13px] leading-relaxed text-muted">
          {methods.length} consulting methods and {rules.length} rules the agents write and review against. {verified} rules are checked
          against a cited source. Each rule says who enforces it.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {["", "code", "llm", "human"].filter((c) => !c || count(c) > 0).map((c) => (
            <button
              key={c || "all"}
              onClick={() => setCheck(c)}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[11.5px] transition",
                check === c ? "border-line-strong bg-white/[0.07] text-fg" : "border-line text-muted hover:text-fg",
              )}
            >
              {c ? `${CHECK[c].label} ${count(c)}` : `All ${rules.length}`}
            </button>
          ))}
        </div>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        {methods.map((m) => (
          <MethodCard key={m.id} m={m} check={check} open={open === m.id} onToggle={() => setOpen(open === m.id ? null : m.id)} />
        ))}
      </div>
      {cases.length > 0 && <Cases cases={cases} />}
    </div>
  );
}

function MethodCard({ m, check, open, onToggle }: { m: KbMethod; check: string; open: boolean; onToggle: () => void }) {
  const rules = m.rules.filter((r) => !check || r.check === check);
  if (check && !rules.length) return null;
  const shown = open ? rules : rules.slice(0, 3);
  return (
    <section className="card min-w-0 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[14px] font-medium">{m.name}</p>
          <p className="text-[11.5px] text-faint">
            {m.category}
            {m.authors.length ? ` · ${m.authors.join(", ")}` : ""}
          </p>
        </div>
        <BookMarked className="size-4 shrink-0 text-faint" />
      </div>
      <p className="mt-2 line-clamp-3 text-[12.5px] leading-relaxed text-muted">{m.summary}</p>
      <ul className="mt-3 space-y-1.5 border-t border-line pt-3">
        {shown.map((r) => {
          const c = CHECK[r.check];
          return (
            <li key={r.id} className="flex gap-2 text-[12px]">
              <span title={c.tip} className={cn("inline-flex w-14 shrink-0 items-center gap-1 text-[10.5px]", c.cls)}>
                <c.icon className="size-3" /> {c.label}
              </span>
              <span className="text-fg/85">
                {r.rule}
                {r.verified && (
                  <span title="Checked against a cited source" className="ml-1 text-pass">
                    ✓
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-[11.5px]">
        {rules.length > 3 && (
          <button onClick={onToggle} className="text-muted hover:text-fg">
            {open ? "Show fewer" : `Show all ${rules.length} rules`}
          </button>
        )}
        {open &&
          m.sources.map((s) =>
            s.url ? (
              <a key={s.cite} href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-faint hover:text-fg">
                {s.cite.split(" - ")[0].slice(0, 40)} <ArrowUpRight className="size-3" />
              </a>
            ) : (
              <span key={s.cite} className="text-faint">
                {s.cite.slice(0, 60)}
              </span>
            ),
          )}
      </div>
    </section>
  );
}

function Cases({ cases }: { cases: KbCase[] }) {
  return (
    <section>
      <p className="flex items-center gap-2 text-[15px] font-medium">
        <Database className="size-4 text-qa" /> What other retailers achieved
      </p>
      <p className="mt-1 text-[12.5px] text-muted">Real cases the agents compare targets against, with caveats kept.</p>
      <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {cases.map((c) => (
          <div key={c.id} className="card p-4 text-[12.5px]">
            <div className="flex items-center gap-2">
              <p className="min-w-0 flex-1 font-medium">{c.retailer}</p>
              <Grade g={c.reliability} />
            </div>
            <p className="text-[11px] text-faint">{[c.geography, c.year].filter(Boolean).join(" · ")}</p>
            <p className="mt-2 text-fg/85">{c.result}</p>
            {c.caveats && <p className="mt-1.5 text-[11.5px] text-muted">Caveat: {c.caveats}</p>}
          </div>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ graph loader */

export function useGraph(run = "latest") {
  return useLoad<KnowledgeGraph>(() => kb.graph(run), [run]);
}
