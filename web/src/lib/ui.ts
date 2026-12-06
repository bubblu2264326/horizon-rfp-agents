import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import type { Agent } from "./api";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const AGENT_COLOR: Record<Agent, string> = {
  research: "#38bdf8",
  strategy: "#a78bfa",
  qa: "#f5a524",
  system: "#94a3b8",
};

export const usd = (n: number | undefined | null, digits = 4) =>
  n == null ? "–" : `$${n.toFixed(digits)}`;

export const secs = (n: number | undefined | null) => {
  if (n == null) return "–";
  if (n < 60) return `${n.toFixed(1)}s`;
  const m = Math.floor(n / 60);
  return `${m}m ${Math.round(n % 60)}s`;
};

export function runLabel(id: string) {
  // 20261206-164604-base -> "6 Dec, 16:46"
  const m = id.match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/);
  if (!m) return id;
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  return d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Format a KPI value in its own unit: 575 "$M" -> "$575M", 85 "%" -> "85%". */
export function kpiValue(v: number, unit: string) {
  const n = Number.isInteger(v) ? v.toString() : v.toFixed(2).replace(/\.?0+$/, "");
  if (unit === "$M") return `$${n}M`;
  if (unit === "%") return `${n}%`;
  return `${n} ${unit}`;
}

/** "just now", "12 min ago", "3 h ago", else the date. */
export function ago(epochSeconds: number | null | undefined) {
  if (!epochSeconds) return "";
  const d = Date.now() / 1000 - epochSeconds;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return new Date(epochSeconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function agentOf(node: string | null | undefined): Agent {
  switch (node) {
    case "research":
    case "research_address":
      return "research";
    case "storyboard":
    case "write_slides":
    case "revise":
      return "strategy";
    case "qa":
    case "skeleton_review":
      return "qa";
    default:
      return "system";
  }
}
