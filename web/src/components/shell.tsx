"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  GitBranch,
  LoaderCircle,
  Menu,
  Play,
  Plus,
  RotateCcw,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Run } from "@/lib/api";
import { cn, runLabel, usd } from "@/lib/ui";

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
        Horizon <span className="font-normal text-muted">Agent Studio</span>
      </span>
    </Link>
  );
}

export function StartRunButton({
  mode = "live",
  label,
  compact,
}: {
  mode?: "live" | "replay";
  label?: string;
  compact?: boolean;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  return (
    <button
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          const run = await api.start(mode);
          toast.success(
            mode === "replay"
              ? "Replay started: recorded responses, $0"
              : "Live run started",
          );
          router.push(`/runs/${run.id}`);
        } catch (e) {
          toast.error(`Could not start run: ${(e as Error).message}`);
        } finally {
          setBusy(false);
        }
      }}
      className={cn(
        "group inline-flex items-center gap-2 rounded-lg font-medium transition-all disabled:opacity-60",
        mode === "live"
          ? "bg-fg text-ink hover:bg-white hover:shadow-[0_0_30px_-6px_rgba(255,255,255,0.5)]"
          : "border border-line-strong bg-white/[0.03] text-fg hover:bg-white/[0.07]",
        compact ? "px-3 py-1.5 text-[12px]" : "px-4 py-2.5 text-[13px]",
      )}
    >
      {busy ? (
        <LoaderCircle className="size-3.5 animate-spin" />
      ) : mode === "live" ? (
        <Play className="size-3.5 fill-current" />
      ) : (
        <RotateCcw className="size-3.5" />
      )}
      {label ?? (mode === "live" ? "Run live" : "Replay ($0)")}
    </button>
  );
}

const DOT: Record<Run["status"], string> = {
  queued: "bg-faint",
  running: "bg-brand animate-pulse",
  succeeded: "bg-pass",
  failed: "bg-fail",
};

/** Logo, actions and run history. `onNavigate` lets the mobile drawer close itself on tap. */
function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { runs, offline } = useRuns();
  const path = usePathname();
  return (
    <>
      <div className="px-4 pb-3 pt-4">
        <Logo />
      </div>
      <div className="flex gap-2 px-4 pb-4">
        <Link
          onClick={onNavigate}
          href="/"
          className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] py-1.5 text-[12px] text-fg transition hover:bg-white/[0.07]"
        >
          <Plus className="size-3.5" /> New run
        </Link>
        <Link
          onClick={onNavigate}
          href="/revise"
          className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] py-1.5 text-[12px] text-fg transition hover:bg-white/[0.07]"
        >
          <GitBranch className="size-3.5" /> Revise
        </Link>
      </div>
      <p className="px-4 pb-1.5 text-[11px] uppercase tracking-[0.08em] text-faint">
        Runs
      </p>
      <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-4">
        {offline && (
          <p className="mx-2 rounded-md border border-fail/30 bg-fail/5 p-2 text-[11px] text-fail">
            API offline. Start it with{" "}
            <code className="font-mono">uv run horizon serve</code>
          </p>
        )}
        {runs == null &&
          !offline &&
          Array.from({ length: 5 }).map((_, i) => (
            <div
              key={i}
              className="mx-2 my-1 h-10 animate-pulse rounded-md bg-white/[0.03]"
            />
          ))}
        <AnimatePresence initial={false}>
          {runs?.map((r) => {
            const active = path === `/runs/${r.id}`;
            return (
              <motion.div
                key={r.id}
                layout
                initial={{ opacity: 0, x: -8 }}
                animate={{ opacity: 1, x: 0 }}
              >
                <Link
                  onClick={onNavigate}
                  href={`/runs/${r.id}`}
                  className={cn(
                    "relative block rounded-md px-2.5 py-2 transition-colors",
                    active ? "bg-white/[0.06]" : "hover:bg-white/[0.03]",
                  )}
                >
                  {active && (
                    <motion.span
                      layoutId="run-active"
                      className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-brand"
                    />
                  )}
                  <div className="flex items-center gap-2 text-[12px]">
                    <span
                      className={cn("size-1.5 rounded-full", DOT[r.status])}
                    />
                    <span className="text-fg/90">{runLabel(r.id)}</span>
                    <span
                      className={cn(
                        "ml-auto rounded px-1.5 font-mono text-[10px]",
                        r.kind === "revised"
                          ? "bg-strategy/10 text-strategy"
                          : "bg-white/5 text-muted",
                      )}
                    >
                      {r.kind}
                    </span>
                  </div>
                  <div className="mt-0.5 flex gap-2 pl-3.5 font-mono text-[10px] text-faint">
                    <span>{r.mode}</span>
                    {r.summary?.gates_total ? (
                      <span>
                        gates {r.summary.gates_passed}/{r.summary.gates_total}
                      </span>
                    ) : null}
                    {r.summary?.usd_paid != null && r.mode === "live" && (
                      <span>{usd(r.summary.usd_paid, 3)}</span>
                    )}
                  </div>
                </Link>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </nav>
    </>
  );
}

export function Sidebar() {
  return (
    <aside className="sticky top-0 hidden h-dvh w-64 shrink-0 flex-col border-r border-line bg-ink/60 backdrop-blur-xl md:flex">
      <SidebarContent />
    </aside>
  );
}

/** Phones and narrow windows: a top bar with the run history in a slide-in drawer. */
function MobileNav() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <>
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-ink/80 px-4 py-3 backdrop-blur-xl md:hidden">
        <Logo />
        <button
          aria-label="Open runs"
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
              className="fixed inset-y-0 left-0 z-50 flex w-[82vw] max-w-72 flex-col border-r border-line bg-ink md:hidden"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 380, damping: 36 }}
            >
              <button
                aria-label="Close"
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
    <div className="backdrop flex min-h-dvh flex-col md:flex-row">
      <Sidebar />
      <MobileNav />
      <main className="min-w-0 flex-1 overflow-x-hidden">{children}</main>
    </div>
  );
}
