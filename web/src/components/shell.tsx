"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useId, useState, useSyncExternalStore } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  BookOpenText,
  ChevronRight,
  CircleAlert,
  GitBranch,
  Globe2,
  House,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Sparkles,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type RfpDoc, type Run } from "@/lib/api";
import { useConfig, useHealth } from "@/lib/use-api";
import { ago, cn, residencyLabel, runLabel, STATUS } from "@/lib/ui";
import { ThemeToggle } from "@/components/theme";
import { SIDEBAR_KEY } from "@/lib/theme-boot";

/* One poll of the proposal list shared by every component that shows it (sidebar, top bar, home). */
type RunsState = { runs: Run[] | null; offline: boolean };
let runsState: RunsState = { runs: null, offline: false };
const runsListeners = new Set<() => void>();
let runsTimer: ReturnType<typeof setInterval> | null = null;
function fetchRuns() {
  api
    .runs()
    .then((r) => (runsState = { runs: r, offline: false }))
    .catch(() => (runsState = { ...runsState, offline: true }))
    .finally(() => runsListeners.forEach((l) => l()));
}
function subscribeRuns(l: () => void) {
  runsListeners.add(l);
  if (!runsTimer) {
    fetchRuns();
    runsTimer = setInterval(fetchRuns, 4000);
  }
  return () => {
    runsListeners.delete(l);
    if (!runsListeners.size && runsTimer) {
      clearInterval(runsTimer);
      runsTimer = null;
    }
  };
}
const SERVER_RUNS: RunsState = { runs: null, offline: false };

export function useRuns() {
  const s = useSyncExternalStore(subscribeRuns, () => runsState, () => SERVER_RUNS);
  return { runs: s.runs, offline: s.offline, refresh: fetchRuns };
}

export function LogoMark({ className }: { className?: string }) {
  // Unique gradient ids: two marks share the page (wordmark and rail), and a hidden one would own shared ids.
  const id = useId().replace(/:/g, "");
  return (
      <svg viewBox="0 0 64 64" className={cn("size-7 shrink-0 drop-shadow-[0_0_18px_rgba(240,102,58,0.35)]", className)} aria-hidden="true">
        <defs>
          <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#1B2B5C" />
            <stop offset="1" stopColor="#0A1330" />
          </linearGradient>
          <linearGradient id={`${id}-ink`} x1="0" y1="1" x2="1" y2="0">
            <stop offset="0" stopColor="#F0663A" />
            <stop offset=".55" stopColor="#F59B4C" />
            <stop offset="1" stopColor="#F3C969" />
          </linearGradient>
        </defs>
        <rect width="64" height="64" rx="15" fill={`url(#${id}-bg)`} />
        <rect x=".75" y=".75" width="62.5" height="62.5" rx="14.25" fill="none" stroke="#fff" strokeOpacity=".14" strokeWidth="1.5" />
        <path d="M15 46 V19 L28.5 40 L49 17 V46" fill="none" stroke={`url(#${id}-ink)`} strokeWidth="6.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <Link href="/" className={cn("flex min-w-0 items-center gap-2.5", className)}>
      <LogoMark />
      <span className="sb-fade truncate whitespace-nowrap text-[15px] font-semibold tracking-tight">
        Mandate <span className="text-[12.5px] font-normal text-muted">Proposal studio</span>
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

/** Who the proposal is for ("Horizon Retail Group"), falling back to its headline for older runs. */
export function proposalName(r: Run) {
  return r.summary?.client ?? proposalTitle(r);
}

const initials = (name: string) =>
  name
    .replace(/[^A-Za-z0-9 ]/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("") || "P";

/* Sidebar state lives on <html data-sidebar>, applied before first paint (see lib/theme-boot.ts). */
function sidebarCollapsed() {
  return document.documentElement.dataset.sidebar === "collapsed";
}
function subscribeSidebar(onChange: () => void) {
  const obs = new MutationObserver(onChange);
  obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-sidebar"] });
  return () => obs.disconnect();
}
export function toggleSidebar() {
  const root = document.documentElement;
  const next = !sidebarCollapsed();
  if (next) root.dataset.sidebar = "collapsed";
  else delete root.dataset.sidebar;
  try {
    localStorage.setItem(SIDEBAR_KEY, next ? "collapsed" : "expanded");
  } catch {}
}
export function useSidebarCollapsed() {
  return useSyncExternalStore(subscribeSidebar, sidebarCollapsed, () => false);
}

const NAV = [
  { href: "/", label: "Home", icon: House },
  { href: "/revise", label: "Client change", icon: GitBranch },
  { href: "/knowledge", label: "Knowledge", icon: BookOpenText },
];

function NavLink({ href, label, icon: Icon, active, onNavigate }: (typeof NAV)[number] & { active: boolean; onNavigate?: () => void }) {
  return (
    <Link
      onClick={onNavigate}
      href={href}
      title={label}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex h-9 items-center gap-3 rounded-lg px-2.5 text-[14px] font-medium transition-colors",
        active ? "bg-white/[0.07] text-fg" : "text-muted hover:bg-white/[0.04] hover:text-fg",
      )}
    >
      {active && <motion.span layoutId="nav-page" className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-brand" />}
      <Icon className="size-[18px] shrink-0" />
      <span className="sb-fade truncate whitespace-nowrap">{label}</span>
    </Link>
  );
}

function ProposalRow({ r, active, onNavigate }: { r: Run; active: boolean; onNavigate?: () => void }) {
  const s = r.summary ?? {};
  const allPassed = s.gates_total && s.gates_passed === s.gates_total;
  return (
    <Link
      onClick={onNavigate}
      href={`/runs/${r.id}`}
      title={`${proposalName(r)}: ${proposalTitle(r)}`}
      className={cn(
        "group relative block rounded-lg px-2.5 py-2 transition-colors",
        active ? "bg-white/[0.07]" : "hover:bg-white/[0.04]",
      )}
    >
      {active && <motion.span layoutId="nav-active" className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-brand" />}
      <p className={cn("truncate text-[13.5px] leading-snug", active ? "font-medium text-fg" : "text-fg/85")}>{proposalName(r)}</p>
      <div className="mt-1 flex items-center gap-1.5 overflow-hidden whitespace-nowrap text-[12px] text-faint">
        <span className={cn("size-1.5 shrink-0 rounded-full", STATUS[r.status]?.dot ?? "bg-faint")} />
        <span>{ago(r.created) || runLabel(r.id)}</span>
        {(r.status === "succeeded" || r.status === "awaiting_approval") && s.gates_total ? (
          <span className={allPassed ? "text-pass" : "text-warn"}>
            · {allPassed ? "all checks" : `${s.gates_passed}/${s.gates_total} checks`}
          </span>
        ) : r.status !== "succeeded" && STATUS[r.status] ? (
          <span className={cn("rounded px-1.5", STATUS[r.status].pill)}>{STATUS[r.status].label}</span>
        ) : null}
        {r.kind === "revised" && <span className="rounded bg-strategy/10 px-1.5 text-strategy">change</span>}
        {r.mode === "replay" && <span className="rounded bg-white/5 px-1.5 text-muted">demo</span>}
      </div>
    </Link>
  );
}

/** Collapsed rail: one initials tile per proposal with a status ring; the tooltip says who and where it stands. */
function ProposalTile({ r, active }: { r: Run; active: boolean }) {
  const ring =
    r.status === "running" || r.status === "queued"
      ? "ring-brand"
      : r.status === "awaiting_approval"
        ? "ring-warn"
        : r.status === "succeeded"
          ? "ring-pass/60"
          : "ring-fail/60";
  return (
    <Link
      href={`/runs/${r.id}`}
      title={`${proposalName(r)} · ${STATUS[r.status]?.label ?? r.status} · ${ago(r.created)}`}
      className={cn(
        "grid size-8 place-items-center rounded-lg font-mono text-[11px] ring-1 transition hover:scale-105",
        ring,
        active ? "bg-white/[0.1] text-fg" : "bg-white/[0.04] text-muted hover:text-fg",
      )}
    >
      {initials(proposalName(r))}
    </Link>
  );
}

const RECENT = 8;

/** Logo, primary action, pages and recent proposals. `onNavigate` lets the mobile drawer close itself on tap. */
function SidebarContent({ onNavigate, drawer = false }: { onNavigate?: () => void; drawer?: boolean }) {
  const { runs, offline } = useRuns();
  const path = usePathname();
  const [showAll, setShowAll] = useState(false);
  const list = showAll ? (runs ?? []) : (runs ?? []).slice(0, RECENT);
  return (
    <>
      {/* Logo row; in the rail the mark becomes the expand button on hover */}
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-4 sb-collapsed:justify-center sb-collapsed:px-0">
        <Logo className="sb-collapsed:hidden" />
        <button
          onClick={toggleSidebar}
          aria-label="Expand sidebar"
          title="Expand sidebar (Ctrl+\)"
          className="group/mark relative hidden size-9 place-items-center rounded-lg sb-collapsed:grid"
        >
          <LogoMark className="transition group-hover/mark:scale-75 group-hover/mark:opacity-0" />
          <PanelLeftOpen className="absolute size-[18px] text-muted opacity-0 transition group-hover/mark:opacity-100" />
        </button>
        {!drawer && (
          <button
            onClick={toggleSidebar}
            aria-label="Collapse sidebar"
            title="Collapse sidebar (Ctrl+\)"
            className="grid size-7 shrink-0 place-items-center rounded-md text-faint transition hover:bg-white/[0.06] hover:text-fg sb-collapsed:hidden"
          >
            <PanelLeftClose className="size-4" />
          </button>
        )}
      </div>

      <div className="px-3 pb-3 sb-collapsed:px-3">
        <Link
          onClick={onNavigate}
          href="/new"
          title="New proposal"
          className={cn(
            "flex h-10 items-center gap-2.5 overflow-hidden rounded-lg border px-3 text-[14px] font-medium transition sb-collapsed:justify-center sb-collapsed:px-0",
            path === "/new"
              ? "border-brand/40 bg-brand/20 text-brand"
              : "border-brand/25 bg-brand/10 text-brand hover:border-brand/45 hover:bg-brand/15",
          )}
        >
          <Plus className="size-[18px] shrink-0" />
          <span className="sb-fade whitespace-nowrap sb-collapsed:hidden">New proposal</span>
        </Link>
      </div>

      <div className="space-y-0.5 px-3 pb-4">
        {NAV.map((n) => (
          <NavLink key={n.href} {...n} active={path === n.href} onNavigate={onNavigate} />
        ))}
      </div>

      <div className="mx-3 mb-2 border-t border-line" />
      <p className="sb-fade flex items-center justify-between px-5 pb-1.5 pt-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-faint sb-collapsed:hidden">
        Recent proposals
        {runs && runs.length > 0 && <span className="font-mono font-normal normal-case tracking-normal">{runs.length}</span>}
      </p>

      {/* Expanded list */}
      <nav className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-3 pb-4 sb-collapsed:hidden" aria-label="Recent proposals">
        {offline && (
          <div className="mx-1 flex gap-2 rounded-lg border border-warn/25 bg-warn/5 p-2.5 text-[12px] leading-snug text-warn">
            <CircleAlert className="mt-px size-3.5 shrink-0" />
            <span>Can&apos;t reach the proposal engine. It may be restarting; this list refreshes on its own.</span>
          </div>
        )}
        {runs == null &&
          !offline &&
          Array.from({ length: 5 }).map((_, i) => <div key={i} className="mx-1 my-1.5 h-11 animate-pulse rounded-lg bg-white/[0.03]" />)}
        {runs?.length === 0 && <p className="px-2.5 text-[13px] text-faint">No proposals yet.</p>}
        <AnimatePresence initial={false}>
          {list.map((r) => (
            <motion.div key={r.id} layout initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }}>
              <ProposalRow r={r} active={path === `/runs/${r.id}`} onNavigate={onNavigate} />
            </motion.div>
          ))}
        </AnimatePresence>
        {runs && runs.length > RECENT && (
          <button
            onClick={() => setShowAll((v) => !v)}
            className="mt-1 flex w-full items-center gap-1 rounded-lg px-2.5 py-1.5 text-[12.5px] text-muted transition hover:bg-white/[0.04] hover:text-fg"
          >
            {showAll ? "Show fewer" : `Show all (${runs.length})`}
            <ChevronRight className={cn("size-3.5 transition", showAll && "rotate-90")} />
          </button>
        )}
      </nav>

      {/* Collapsed rail: initials tiles */}
      <nav className="hidden min-h-0 flex-1 flex-col items-center gap-2 overflow-y-auto py-2 sb-collapsed:flex" aria-label="Recent proposals">
        {(runs ?? []).slice(0, 6).map((r) => (
          <ProposalTile key={r.id} r={r} active={path === `/runs/${r.id}`} />
        ))}
        {runs && runs.length > 6 && (
          <button
            onClick={toggleSidebar}
            title={`Show all ${runs.length} proposals`}
            className="grid size-8 place-items-center rounded-lg text-faint transition hover:bg-white/[0.06] hover:text-fg"
          >
            …
          </button>
        )}
      </nav>

      <Residency />
    </>
  );
}

/** Sidebar footer: where the AI processing happens for this deployment. */
function Residency() {
  const res = useConfig()?.residency;
  if (!res) return null;
  const region = residencyLabel(res.profile, res.home_region);
  return (
    <div
      title={`AI processing: ${region.name}${region.where ? ` · ${region.where}` : ""}. ${res.description ?? ""}`}
      className="flex h-12 shrink-0 items-center gap-2.5 border-t border-line px-5 text-[12px] text-muted sb-collapsed:justify-center sb-collapsed:px-0"
    >
      <Globe2 className="size-4 shrink-0 text-research" />
      <span className="sb-fade truncate whitespace-nowrap sb-collapsed:hidden">
        <span className="text-fg/90">AI processing: {region.name}</span>
        {region.where && <span className="text-faint"> · {region.where}</span>}
      </span>
    </div>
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

/** Top-bar dot for the proposal engine; hover or focus shows which backends it runs on. */
function EngineStatus() {
  const { health, down } = useHealth();
  const b = health?.backends;
  const label = down ? "Engine unreachable" : b ? "Engine up" : "Checking the engine…";
  return (
    <div className="group relative">
      <button
        aria-label={label}
        className="flex h-8 items-center gap-2 rounded-lg px-2.5 text-[12.5px] text-muted transition hover:bg-white/[0.05] hover:text-fg"
      >
        <span className="relative flex size-2">
          {!down && b && <span className="absolute inline-flex size-full animate-ping rounded-full bg-pass opacity-40" />}
          <span className={cn("relative inline-flex size-2 rounded-full", down ? "bg-fail" : b ? "bg-pass" : "bg-faint")} />
        </span>
        <span className="hidden lg:inline">{down ? "Engine offline" : "Engine"}</span>
      </button>
      <div className="pointer-events-none absolute right-0 top-full z-50 mt-2 w-64 translate-y-1 rounded-xl border border-line-strong bg-panel p-3.5 text-[12px] leading-relaxed opacity-0 shadow-2xl transition group-focus-within:pointer-events-auto group-focus-within:translate-y-0 group-focus-within:opacity-100 group-hover:pointer-events-auto group-hover:translate-y-0 group-hover:opacity-100">
        <p className={cn("font-medium", down ? "text-fail" : "text-fg")}>{label}</p>
        {b && (
          <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-muted">
            <dt className="text-faint">Run store</dt>
            <dd>{backend(b.store)}</dd>
            <dt className="text-faint">Job queue</dt>
            <dd>{backend(b.queue)}</dd>
            <dt className="text-faint">Live events</dt>
            <dd>{backend(b.events)}</dd>
            <dt className="text-faint">Files</dt>
            <dd>{backend(b.object_store)}</dd>
          </dl>
        )}
      </div>
    </div>
  );
}

const PAGE: Record<string, string> = { "/": "Home", "/new": "New proposal", "/revise": "Client change", "/knowledge": "Knowledge" };

/** Where you are, the engine's health, the theme and (away from Home) the primary action. */
function TopBar() {
  const path = usePathname();
  const { runs } = useRuns();
  const runId = path.startsWith("/runs/") ? path.split("/")[2] : null;
  const run = runId ? runs?.find((r) => r.id === runId) : null;
  return (
    <header className="sticky top-0 z-30 hidden h-14 items-center gap-3 border-b border-line bg-ink/80 px-6 backdrop-blur-xl md:flex">
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-[13px]">
        {runId ? (
          <>
            <Link href="/" className="text-muted transition hover:text-fg">
              Proposals
            </Link>
            <ChevronRight className="size-3.5 shrink-0 text-faint" />
            <span className="truncate font-medium text-fg">{run ? proposalName(run) : runLabel(runId)}</span>
          </>
        ) : (
          <span className="font-medium text-fg">{PAGE[path] ?? "Mandate"}</span>
        )}
      </nav>
      <div className="ml-auto flex items-center gap-1.5">
        <EngineStatus />
        <ThemeToggle />
        {path !== "/" && path !== "/new" && (
          <Link
            href="/new"
            className="ml-1.5 inline-flex h-8 items-center gap-1.5 rounded-lg bg-brand px-3 text-[12.5px] font-medium text-[#fff] shadow-[0_6px_20px_-8px_#f0663a] transition hover:brightness-110"
          >
            <Plus className="size-3.5" /> New proposal
          </Link>
        )}
      </div>
    </header>
  );
}

export function Sidebar() {
  return (
    <aside className="sidebar sticky top-0 z-20 hidden h-dvh w-[264px] shrink-0 flex-col overflow-hidden border-r border-line bg-sidebar shadow-[8px_0_24px_-16px_rgb(0_0_0/0.35)] md:flex sb-collapsed:w-16">
      <SidebarContent />
    </aside>
  );
}

/** Phones and narrow windows: a top bar with the navigation in a slide-in drawer (always expanded). */
function MobileNav() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <>
      <header className="sticky top-0 z-30 flex items-center justify-between gap-2 border-b border-line bg-ink/80 px-4 py-3 backdrop-blur-xl md:hidden">
        <div className="sb-drawer">
          <Logo />
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <button
            aria-label="Open menu"
            onClick={() => setOpen(true)}
            className="grid size-8 place-items-center rounded-lg border border-line-strong bg-white/[0.03]"
          >
            <Menu className="size-4" />
          </button>
        </div>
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
              className="sb-drawer fixed inset-y-0 left-0 z-50 flex w-[84vw] max-w-80 flex-col border-r border-line bg-sidebar md:hidden"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "tween", duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
            >
              <button
                aria-label="Close menu"
                onClick={close}
                className="absolute right-3 top-3.5 z-10 grid size-8 place-items-center rounded-lg text-muted hover:text-fg"
              >
                <X className="size-4" />
              </button>
              <SidebarContent onNavigate={close} drawer />
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <Sidebar />
      <MobileNav />
      <main className="backdrop grain relative min-w-0 flex-1 overflow-x-clip">
        <TopBar />
        {children}
      </main>
    </div>
  );
}
