"use client";

import { useEffect } from "react";
import { animate, motion, useMotionValue, useTransform } from "motion/react";
import { cn } from "@/lib/ui";

/** A number that eases to its new value instead of jumping. */
export function AnimatedNumber({ value, format }: { value: number; format: (n: number) => string }) {
  const mv = useMotionValue(value);
  const text = useTransform(mv, format);
  useEffect(() => {
    const c = animate(mv, value, { duration: 0.8, ease: [0.22, 1, 0.36, 1] });
    return c.stop;
  }, [mv, value]);
  return <motion.span>{text}</motion.span>;
}

export function Stat({
  label,
  children,
  hint,
  className,
}: {
  label: string;
  children: React.ReactNode;
  hint?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("card px-4 py-3", className)}>
      <p className="text-[11px] uppercase tracking-[0.08em] text-faint">{label}</p>
      <div className="mt-1 font-mono text-xl tabular-nums text-fg">{children}</div>
      {hint && <p className="mt-0.5 text-[11px] text-muted">{hint}</p>}
    </div>
  );
}

export function BudgetBar({ spent, budget }: { spent: number; budget: number }) {
  const pct = Math.min(100, (spent / budget) * 100);
  return (
    <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-white/5">
      <motion.div
        className="h-full rounded-full bg-gradient-to-r from-brand/70 to-brand"
        initial={{ width: 0 }}
        animate={{ width: `${Math.max(pct, spent > 0 ? 1.5 : 0)}%` }}
        transition={{ type: "spring", stiffness: 120, damping: 20 }}
      />
    </div>
  );
}
