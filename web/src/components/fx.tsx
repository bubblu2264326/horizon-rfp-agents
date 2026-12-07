"use client";

import { useEffect, useRef } from "react";
import { animate, motion, useInView, useMotionValue, useTransform } from "motion/react";
import { cn } from "@/lib/ui";

/** A card whose border and surface light up under the pointer. */
export function SpotlightCard({
  children,
  className,
  color = "color-mix(in oklab, var(--color-white) 7%, transparent)",
  edge = "color-mix(in oklab, var(--color-white) 35%, transparent)",
}: {
  children: React.ReactNode;
  className?: string;
  color?: string;
  edge?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  return (
    <div
      ref={ref}
      onPointerMove={(e) => {
        const r = ref.current!.getBoundingClientRect();
        ref.current!.style.setProperty("--x", `${e.clientX - r.left}px`);
        ref.current!.style.setProperty("--y", `${e.clientY - r.top}px`);
      }}
      style={{ "--spot": color, "--spot-edge": edge } as React.CSSProperties}
      className={cn("card spotlight", className)}
    >
      {children}
    </div>
  );
}

/** Counts up from zero the first time it scrolls into view. */
export function CountUp({ value, format, duration = 1.4 }: { value: number; format: (n: number) => string; duration?: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true, margin: "-10% 0px" });
  const mv = useMotionValue(0);
  const text = useTransform(mv, format);
  useEffect(() => {
    if (!inView) return;
    const c = animate(mv, value, { duration, ease: [0.16, 1, 0.3, 1] });
    return c.stop;
  }, [inView, mv, value, duration]);
  return <motion.span ref={ref}>{text}</motion.span>;
}

/** Slow-moving colour fields behind the page. Purely decorative. */
export function Aurora({ className }: { className?: string }) {
  return (
    <div aria-hidden className={cn("pointer-events-none absolute inset-0 overflow-hidden", className)}>
      <div className="absolute -left-[10%] -top-[30%] h-[70%] w-[60%] animate-aurora rounded-full bg-brand/20 blur-[120px]" />
      <div
        className="absolute -right-[10%] -top-[20%] h-[60%] w-[50%] animate-aurora rounded-full bg-strategy/15 blur-[120px]"
        style={{ animationDelay: "-6s" }}
      />
      <div
        className="absolute left-[30%] top-[10%] h-[40%] w-[40%] animate-aurora rounded-full bg-research/10 blur-[120px]"
        style={{ animationDelay: "-12s" }}
      />
    </div>
  );
}

/** Section heading with a small eyebrow label, revealed on scroll. */
export function SectionHead({ eyebrow, title, body }: { eyebrow: string; title: React.ReactNode; body?: React.ReactNode }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: "-15% 0px" }}
      transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}
      className="max-w-2xl"
    >
      <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-brand">{eyebrow}</p>
      <h2 className="mt-3 text-[28px] font-semibold leading-tight tracking-tight md:text-[36px]">{title}</h2>
      {body && <p className="mt-3 text-[15px] leading-relaxed text-muted">{body}</p>}
    </motion.div>
  );
}
