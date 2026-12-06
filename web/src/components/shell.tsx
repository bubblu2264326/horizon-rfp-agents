"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { BookOpenText, CircleAlert, FilePlus2, GitBranch, Globe2, LoaderCircle, Menu, Play, Server, Sparkles, X, Zap } from "lucide-react";
import { toast } from "sonner";
import { api, type Run } from "@/lib/api";
import { useConfig, useHealth } from "@/lib/use-api";
import { ago, cn, residencyLabel, runLabel, STATUS } from "@/lib/ui";

export function useRuns() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [offline, setOffline] = useState(false);
  const refresh = useCallback(() => {
    api
      .runs()
      .then((r) => {
        setRuns(r);
        setOffline(false);
      })
      .catch(() => setOffline(true));
  }, []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
  }, [refresh]);
  return { runs, offline, refresh };
}

export function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5">
      <span className="relative grid size-7 place-items-center rounded-lg bg-gradient-to-br from-brand to-[#B5462A] shadow-[0_0_24px_-4px_#f0663a]">
        <span className="absolute inset-[5px] rounded-[4px] border border-white/60" />
        <span className="size-1.5 rounded-full bg-white" />
      </span>
      <span className="text-[14px] font-semibold tracking-tight">
        Horizon <span className="font-normal text-muted">Proposal Studio</span>
      </span>
    </Link>
  );
}

/* ------------------------------------------------------------------ starting a proposal */

/** Starts a proposal and opens it. "demo" replays the recorded run: instant and free. */
export function useStartProposal() {
  const router = useRouter();
  const [busy, setBusy] = useState<"live" | "replay" | "refresh" | null>(null);
  const start = async (mode: "live" | "replay" | "refresh", requireApproval: boolean | null = null) => {
    setBusy(mode);
    try {
      const run = await api.start(mode, requireApproval);
      toast.success(mode === "replay" ? "Demo started" : "Proposal started", {
        description: mode === "replay" ? "Replaying a recorded run. Ready in a few seconds." : mode === "refresh" ? "Every step is redone. Usually 2 to 5 minutes." : "Seconds if the brief is unchanged, otherwise 2 to 5 minutes.",
      });
      router.push(`/runs/${run.id}`);
    } catch (e) {
      toast.error("Could not start the proposal", { description: (e as Error).message });
      setBusy(null);
    }
  };
  return { start, busy };
}

/** Primary action with a confirmation step, because a real run spends AI credit. */
export function GenerateButton({ size = "lg", className }: { size?: "sm" | "lg"; className?: string }) {
  const [open, setOpen] = useState(false);
  const [fresh, setFresh] = useState(false);
  const [review, setReview] = useState(false);
  const { start, busy } = useStartProposal();
  // Unticked leaves the server's default (HORIZON_REQUIRE_APPROVAL), so a deployment can make review mandatory.
  const approval = review ? true : null;
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className={cn(
          "glow-border group inline-flex items-center justify-center gap-2 rounded-xl font-medium text-fg transition hover:shadow-[0_0_40px_-10px_#f0663a]",
          size === "lg" ? "px-5 py-3 text-[14px]" : "px-3 py-2 text-[12px]",
          className,
        )}
      >
        <Sparkles className="size-4 text-brand transition group-hover:rotate-12" />
        Generate proposal
      </button>
      <Dialog open={open} onClose={() => setOpen(false)}>
        <p className="text-[17px] font-semibold">Generate a new proposal?</p>
        <p className="mt-2 text-[13px] leading-relaxed text-muted">
          The three agents research the brief, write the deck and review it. You can watch every step as it happens.
        </p>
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
        <p className="mt-3 text-[12px] leading-relaxed text-faint">
          If the brief hasn&apos;t changed since the last proposal, answers already worked out are reused: it&apos;s ready in
          seconds and costs nothing.
        </p>
        <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-[12.5px] transition hover:bg-white/[0.03]">
          <input
            type="checkbox"
            checked={fresh}
            onChange={(e) => setFresh(e.target.checked)}
            className="mt-0.5 size-3.5 accent-[#f0663a]"
          />
          <span>
            <span className="font-medium">Redo every step from scratch</span>
            <span className="block text-faint">For a second take on the same brief. Always takes the full time and cost.</span>
          </span>
        </label>
        <label className="mt-2 flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-[12.5px] transition hover:bg-white/[0.03]">
          <input
            type="checkbox"
            checked={review}
            onChange={(e) => setReview(e.target.checked)}
            className="mt-0.5 size-3.5 accent-[#f0663a]"
          />
          <span>
            <span className="font-medium">Require a named reviewer before the deck is released</span>
            <span className="block text-faint">The deck can&apos;t be downloaded until someone approves it here. Use it for client work.</span>
          </span>
        </label>
        <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            onClick={() => start("replay", approval)}
            disabled={busy != null}
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-line-strong px-4 py-2 text-[13px] text-muted transition hover:bg-white/[0.05] hover:text-fg disabled:opacity-50"
          >
            {busy === "replay" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Zap className="size-3.5" />}
            Instant demo (free)
          </button>
          <button
            onClick={() => start(fresh ? "refresh" : "live", approval)}
            disabled={busy != null}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-fg px-4 py-2 text-[13px] font-medium text-ink transition hover:bg-white disabled:opacity-50"
          >
            {busy === "live" || busy === "refresh" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Play className="size-3.5 fill-current" />}
            Generate
          </button>
        </div>
      </Dialog>
    </>
  );
}

export function Dialog({ open, onClose, children }: { open: boolean; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-[70] flex items-end justify-center bg-black/70 p-4 backdrop-blur-sm sm:items-center"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onClick={onClose}
        >
          <motion.div
            role="dialog"
            aria-modal
            className="w-full max-w-md rounded-2xl border border-line-strong bg-panel p-6 shadow-2xl"
            initial={{ y: 24, scale: 0.97, opacity: 0 }}
            animate={{ y: 0, scale: 1, opacity: 1 }}
            exit={{ y: 16, opacity: 0 }}
            transition={{ type: "spring", stiffness: 320, damping: 28 }}
            onClick={(e) => e.stopPropagation()}
          >
            {children}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

/* ------------------------------------------------------------------ navigation */

export function proposalTitle(r: Run) {
  if (r.status === "running") return "Building proposal…";
  if (r.status === "queued") return "Waiting to start…";
  if (r.status === "failed") return "Proposal failed";
  if (r.status === "cancelled") return "Proposal cancelled";
  return r.summary?.headline ?? `Proposal of ${runLabel(r.id)}`;
}

function NavItem({ r, active, onNavigate }: { r: Run; active: boolean; onNavigate?: () => void }) {
  const s = r.summary ?? {};
  const allPassed = s.gates_total && s.gates_passed === s.gates_total;
  return (
    <Link
      onClick={onNavigate}
      href={`/runs/${r.id}`}
      className={cn("relative block rounded-lg px-3 py-2.5 transition-colors", active ? "bg-white/[0.06]" : "hover:bg-white/[0.03]")}
    >
      {active && <motion.span layoutId="nav-active" className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-brand" />}
      <p className={cn("line-clamp-2 text-[12.5px] leading-snug", active ? "text-fg" : "text-fg/80")}>{proposalTitle(r)}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-faint">
        <span className={cn("size-1.5 rounded-full", STATUS[r.status]?.dot ?? "bg-faint")} />
        <span>{ago(r.created) || runLabel(r.id)}</span>
        {(r.status === "awaiting_approval" || r.status === "rejected" || r.status === "cancelled") && (
          <span className={cn("rounded px-1.5", STATUS[r.status].pill)}>{STATUS[r.status].label}</span>
        )}
        {r.kind === "revised" && <span className="rounded bg-strategy/10 px-1.5 text-strategy">client change</span>}
        {r.mode === "replay" && <span className="rounded bg-white/5 px-1.5 text-muted">demo</span>}
        {(r.status === "succeeded" || r.status === "awaiting_approval") && s.gates_total ? (
          <span className={allPassed ? "text-pass" : "text-warn"}>
            {allPassed ? "✓ all checks" : `${s.gates_passed}/${s.gates_total} checks`}
          </span>
        ) : null}
      </div>
    </Link>
  );
}

/** Logo, actions and proposal history. `onNavigate` lets the mobile drawer close itself on tap. */
function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { runs, offline } = useRuns();
  const path = usePathname();
  return (
    <>
      <div className="px-4 pb-4 pt-4">
        <Logo />
      </div>
      <div className="space-y-1 px-3 pb-4">
        <Link
          onClick={onNavigate}
          href="/"
          className={cn(
            "flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition",
            path === "/" ? "bg-white/[0.06] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
          )}
        >
          <FilePlus2 className="size-4" /> New proposal
        </Link>
        <Link
          onClick={onNavigate}
          href="/revise"
          className={cn(
            "flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition",
            path === "/revise" ? "bg-white/[0.06] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
          )}
        >
          <GitBranch className="size-4" /> Client change
        </Link>
        <Link
          onClick={onNavigate}
          href="/knowledge"
          className={cn(
            "flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition",
            path === "/knowledge" ? "bg-white/[0.06] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
          )}
        >
          <BookOpenText className="size-4" /> Knowledge
        </Link>
      </div>
      <p className="px-6 pb-2 text-[10.5px] font-medium uppercase tracking-[0.12em] text-faint">Proposals</p>
      <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4">
        {offline && (
          <div className="mx-1 flex gap-2 rounded-lg border border-warn/25 bg-warn/5 p-2.5 text-[11.5px] leading-snug text-warn">
            <CircleAlert className="mt-px size-3.5 shrink-0" />
            <span>
              Can&apos;t reach the proposal engine. It may be restarting; this list refreshes on its own.
            </span>
          </div>
        )}
        {runs == null &&
          !offline &&
          Array.from({ length: 5 }).map((_, i) => <div key={i} className="mx-1 my-1.5 h-12 animate-pulse rounded-lg bg-white/[0.03]" />)}
        {runs?.length === 0 && <p className="px-3 text-[12px] text-faint">No proposals yet.</p>}
        <AnimatePresence initial={false}>
          {runs?.map((r) => (
            <motion.div key={r.id} layout initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }}>
              <NavItem r={r} active={path === `/runs/${r.id}`} onNavigate={onNavigate} />
            </motion.div>
          ))}
        </AnimatePresence>
      </nav>
      <SystemStatus />
    </>
  );
}

const BACKEND_LABEL: Record<string, string> = {
  file: "files",
  inline: "in-process",
  db: "database",
  local: "local",
  redis: "Redis",
  s3: "S3",
};
const backend = (v: string | undefined) => (v ? (BACKEND_LABEL[v] ?? v.replace(/^sql:/, "")) : "–");

/** Footer of the sidebar: where data is processed, and which backends the engine runs on. */
function SystemStatus() {
  const { health, down } = useHealth();
  const cfg = useConfig();
  const b = health?.backends;
  const res = cfg?.residency;
  const region = res ? residencyLabel(res.profile, res.home_region) : null;
  return (
    <div className="space-y-2 border-t border-line px-5 py-3.5 text-[11px] leading-snug">
      {region && (
        <p className="flex items-start gap-2 text-muted" title={res?.description}>
          <Globe2 className="mt-px size-3.5 shrink-0 text-research" />
          <span>
            <span className="text-fg/90">AI processing: {region.name}</span>
            {region.where && <span className="text-faint"> · {region.where}</span>}
          </span>
        </p>
      )}
      <p className="flex items-start gap-2 text-faint">
        <Server className={cn("mt-px size-3.5 shrink-0", down ? "text-fail" : health ? "text-pass" : "text-faint")} />
        {down ? (
          <span className="text-fail">Engine unreachable</span>
        ) : b ? (
          <span title="Run store · job queue · live events · file storage">
            <span className="text-muted">Engine up</span> · store {backend(b.store)} · queue {backend(b.queue)} · events{" "}
            {backend(b.events)} · files {backend(b.object_store)}
          </span>
        ) : (
          <span>Checking the engine…</span>
        )}
      </p>
    </div>
  );
}

export function Sidebar() {
  return (
    <aside className="sticky top-0 hidden h-dvh w-72 shrink-0 flex-col border-r border-line bg-ink/70 backdrop-blur-xl md:flex">
      <SidebarContent />
    </aside>
  );
}

/** Phones and narrow windows: a top bar with the navigation in a slide-in drawer. */
function MobileNav() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <>
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-ink/80 px-4 py-3 backdrop-blur-xl md:hidden">
        <Logo />
        <button
          aria-label="Open menu"
          onClick={() => setOpen(true)}
          className="grid size-9 place-items-center rounded-lg border border-line-strong bg-white/[0.03]"
        >
          <Menu className="size-4" />
        </button>
      </header>
      <AnimatePresence>
        {open && (
          <>
            <motion.div
              className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm md:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={close}
            />
            <motion.aside
              className="fixed inset-y-0 left-0 z-50 flex w-[84vw] max-w-80 flex-col border-r border-line bg-ink md:hidden"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 380, damping: 36 }}
            >
              <button
                aria-label="Close menu"
                onClick={close}
                className="absolute right-3 top-3.5 grid size-8 place-items-center rounded-lg text-muted hover:text-fg"
              >
                <X className="size-4" />
              </button>
              <SidebarContent onNavigate={close} />
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="backdrop grain flex min-h-dvh flex-col md:flex-row">
      <Sidebar />
      <MobileNav />
      <main className="relative min-w-0 flex-1 overflow-x-hidden">{children}</main>
    </div>
  );
}
