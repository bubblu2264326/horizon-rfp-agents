"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Expand, Lock, Play, Presentation, ShieldAlert, ShieldCheck, ShieldX } from "lucide-react";
import { api, type DeckQa } from "@/lib/api";
import { cn } from "@/lib/ui";

const W = 1600;
const H = 900;

/**
 * The animated HTML deck (deck.html), scaled to fit its column. Clicks, arrow keys and swipes go to the deck itself;
 * the full-screen button presents it edge to edge. Runs that have one also offer the animated walkthrough
 * (story.html): a short click-through film of the proposal, built from the same facts as the deck.
 */
export function DeckPlayer({ id, withheld, rejected }: { id: string; withheld: boolean; rejected?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const [scale, setScale] = useState(0);
  const [full, setFull] = useState(false);
  const [view, setView] = useState<"deck" | "story">("deck");
  const [hasStory, setHasStory] = useState(false);

  useEffect(() => {
    if (withheld) return;
    let live = true;
    api.probe(id, "story.html").then((s) => live && setHasStory(s === 200));
    return () => {
      live = false;
    };
  }, [id, withheld]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const fit = () => {
      const r = el.getBoundingClientRect();
      setScale(Math.min(r.width / W, (document.fullscreenElement === el ? r.height : Infinity) / H));
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    const onFs = () => {
      setFull(document.fullscreenElement === el);
      fit();
      frame.current?.focus();
    };
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      ro.disconnect();
      document.removeEventListener("fullscreenchange", onFs);
    };
  }, [withheld]);

  if (withheld)
    return (
      <div className="card grid aspect-video place-items-center p-6 text-center">
        <div className="max-w-sm">
          {rejected ? <ShieldX className="mx-auto size-7 text-fail" /> : <Lock className="mx-auto size-7 text-warn" />}
          <p className="mt-3 text-[15px] font-medium">{rejected ? "This deck was rejected" : "The deck is withheld"}</p>
          <p className="mt-1 text-[13px] text-muted">
            {rejected
              ? "A reviewer rejected it, so it can't be presented or downloaded. The slides tab still shows the content for reference."
              : "It can be presented once a named reviewer approves it. Until then, the slides tab shows the content for review."}
          </p>
        </div>
      </div>
    );

  const url = api.fileUrl(id, view === "story" ? "story.html" : "deck.html");
  return (
    <div>
      <div
        ref={box}
        className={cn(
          "relative w-full overflow-hidden rounded-xl bg-black shadow-[0_0_0_1px_rgba(255,255,255,0.08),0_20px_50px_-20px_rgba(0,0,0,0.8)]",
          full ? "grid h-full place-items-center rounded-none" : "aspect-video",
        )}
      >
        {scale > 0 && (
          <div style={{ width: W * scale, height: H * scale }} className="relative overflow-hidden">
            <iframe
              ref={frame}
              src={url}
              key={view}
              title={view === "story" ? "Proposal walkthrough" : "Proposal deck"}
              width={W}
              height={H}
              style={{ transform: `scale(${scale})`, transformOrigin: "0 0" }}
              className="absolute left-0 top-0 border-0"
              allow="fullscreen"
            />
          </div>
        )}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-[12.5px]">
        {hasStory && (
          <div className="inline-flex rounded-lg border border-line-strong p-0.5" role="tablist" aria-label="View">
            {(
              [
                ["story", "Walkthrough", Play],
                ["deck", "Full deck", Presentation],
              ] as const
            ).map(([v, label, Icon]) => (
              <button
                key={v}
                role="tab"
                aria-selected={view === v}
                onClick={() => setView(v)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 transition",
                  view === v ? "bg-white/10 text-fg" : "text-muted hover:text-fg",
                )}
              >
                <Icon className="size-3.5" /> {label}
              </button>
            ))}
          </div>
        )}
        <button
          onClick={() => box.current?.requestFullscreen?.()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-fg px-3 py-1.5 font-medium text-ink transition hover:bg-white"
        >
          <Expand className="size-3.5" /> Full screen
        </button>
        <a
          href={url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong px-3 py-1.5 text-muted transition hover:text-fg"
        >
          Open in new tab <ArrowUpRight className="size-3 text-faint" />
        </a>
        <span className="text-faint">
          {view === "story"
            ? "A two-minute animated walkthrough. Click or press → to move on; P plays it by itself."
            : "Click, or use the arrow keys, to step through the slides."}
        </span>
      </div>
    </div>
  );
}

/** Visual QA of the rendered deck: errors block nothing on their own, but a partner should know before presenting. */
export function DeckQaBadge({ qa }: { qa: DeckQa }) {
  const [open, setOpen] = useState(false);
  const tone = qa.errors ? "fail" : qa.warnings ? "warn" : "pass";
  const Icon = qa.errors ? ShieldX : qa.warnings ? ShieldAlert : ShieldCheck;
  return (
    <div className="text-[12.5px]">
      <button
        onClick={() => setOpen((o) => !o)}
        disabled={!qa.issues.length}
        title="Layout check of every slide: text inside its box, no overflow, readable contrast, not too dense, PowerPoint and web match"
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1",
          tone === "pass" && "border-pass/25 text-pass",
          tone === "warn" && "border-warn/30 text-warn",
          tone === "fail" && "border-fail/30 text-fail",
        )}
      >
        <Icon className="size-3.5" />
        Layout check: {qa.errors} error{qa.errors === 1 ? "" : "s"} · {qa.warnings} warning{qa.warnings === 1 ? "" : "s"}
      </button>
      {open && (
        <ul className="mt-2 space-y-1 rounded-lg border border-line bg-black/20 p-3 text-[12px]">
          {qa.issues.slice(0, 20).map((i, k) => (
            <li key={k} className="flex gap-2">
              <span className={cn("w-14 shrink-0", i.severity === "error" ? "text-fail" : "text-warn")}>{i.severity}</span>
              <span className="w-10 shrink-0 font-mono text-faint">{i.slide}</span>
              <span className="text-muted">
                {i.check}
                {i.detail ? `: ${i.detail}` : ""}
                {i.element ? <span className="text-faint"> ({i.element})</span> : null}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
