"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { BookOpenText, CircleAlert, FilePlus2, GitBranch, Globe2, House, Menu, Server, Sparkles, X } from "lucide-react";
import { toast } from "sonner";
import { api, type RfpDoc, type Run } from "@/lib/api";
import { useConfig, useHealth } from "@/lib/use-api";
import { ago, cn, residencyLabel, runLabel, STATUS } from "@/lib/ui";
import { ThemeToggle } from "@/components/theme";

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
      <svg viewBox="0 0 64 64" className="size-7 drop-shadow-[0_0_18px_rgba(240,102,58,0.35)]" aria-hidden="true">
        <defs>
          <linearGradient id="mk-bg" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#1B2B5C" />
            <stop offset="1" stopColor="#0A1330" />
          </linearGradient>
          <linearGradient id="mk-ink" x1="0" y1="1" x2="1" y2="0">
            <stop offset="0" stopColor="#F0663A" />
            <stop offset=".55" stopColor="#F59B4C" />
            <stop offset="1" stopColor="#F3C969" />
          </linearGradient>
        </defs>
        <rect width="64" height="64" rx="15" fill="url(#mk-bg)" />
        <rect x=".75" y=".75" width="62.5" height="62.5" rx="14.25" fill="none" stroke="#fff" strokeOpacity=".14" strokeWidth="1.5" />
        <path d="M15 46 V19 L28.5 40 L49 17 V46" fill="none" stroke="url(#mk-ink)" strokeWidth="6.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="text-[14px] font-semibold tracking-tight">
        Mandate <span className="font-normal text-muted">Proposal studio</span>
      </span>
    </Link>
  );
}

/* ------------------------------------------------------------------ starting a proposal */

/** Starts a proposal and opens it. "replay" replays the recorded sample run: instant and free. `rfp` runs a client's own brief. */
export function useStartProposal() {
  const router = useRouter();
  const [busy, setBusy] = useState<"live" | "replay" | "refresh" | null>(null);
  const start = async (mode: "live" | "replay" | "refresh", requireApproval: boolean | null = null, rfp: RfpDoc | null = null) => {
    setBusy(mode);
    try {
      const run = await api.start(mode, requireApproval, rfp);
      toast.success(mode === "replay" ? "Demo started" : "Proposal started", {
        description:
          mode === "replay"
            ? "Replaying a recorded run. Ready in a few seconds."
            : mode === "refresh" || rfp
              ? "Every step runs on this brief. Usually 2 to 5 minutes."
              : "Seconds if the brief is unchanged, otherwise 2 to 5 minutes.",
      });
      router.push(`/runs/${run.id}`);
    } catch (e) {
      toast.error("Could not start the proposal", { description: (e as Error).message });
      setBusy(null);
    }
  };
  return { start, busy };
}

/** Primary action: opens the new-proposal steps (choose the brief, check it, generate). */
export function GenerateButton({ size = "lg", className, label = "New proposal" }: { size?: "sm" | "lg"; className?: string; label?: string }) {
  return (
    <Link
      href="/new"
      className={cn(
        "glow-border group inline-flex items-center justify-center gap-2 rounded-xl font-medium text-fg transition hover:shadow-[0_0_40px_-10px_#f0663a]",
        size === "lg" ? "px-5 py-3 text-[14px]" : "px-3 py-2 text-[12px]",
        className,
      )}
    >
      <Sparkles className="size-4 text-brand transition group-hover:rotate-12" />
      {label}
    </Link>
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
      <div className="flex items-center justify-between gap-2 px-4 pb-4 pt-4">
        <Logo />
        <ThemeToggle />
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
          <House className="size-4" /> Home
        </Link>
        <Link
          onClick={onNavigate}
          href="/new"
          className={cn(
            "flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition",
            path === "/new" ? "bg-white/[0.06] text-fg" : "text-muted hover:bg-white/[0.03] hover:text-fg",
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
