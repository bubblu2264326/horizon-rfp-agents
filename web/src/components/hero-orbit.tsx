"use client";

import { motion } from "motion/react";
import { Microscope, PenTool, ShieldCheck } from "lucide-react";
import { AGENT_COLOR } from "@/lib/ui";

/**
 * The hero illustration: three agents handing typed artefacts to each other around the deck they build.
 * Geometry lives in one 560×460 coordinate space; the SVG draws the paths and moving packets, and HTML
 * overlays (positioned in percentages of the same space) carry the icons and labels so text stays crisp.
 */
const W = 560;
const H = 460;
const P = {
  research: { x: 100, y: 118 },
  strategy: { x: 460, y: 118 },
  qa: { x: 280, y: 392 },
  core: { x: 280, y: 222 },
};

const PATHS = {
  rs: `M${P.research.x},${P.research.y} Q280,8 ${P.strategy.x},${P.strategy.y}`,
  sq: `M${P.strategy.x},${P.strategy.y} Q470,320 ${P.qa.x},${P.qa.y}`,
  qr: `M${P.qa.x},${P.qa.y} Q90,320 ${P.research.x},${P.research.y}`,
  qs: `M${P.qa.x},${P.qa.y} Q380,250 ${P.strategy.x},${P.strategy.y}`,
};

const pct = (x: number, y: number) => ({ left: `${(x / W) * 100}%`, top: `${(y / H) * 100}%` });

function Packet({ path, color, dur, begin, r = 3.5 }: { path: string; color: string; dur: number; begin: number; r?: number }) {
  return (
    <g className="motion-packet">
      <circle r={r * 3} fill={color} opacity={0.18} filter="url(#blur)">
        <animateMotion dur={`${dur}s`} begin={`${begin}s`} repeatCount="indefinite" path={path} />
      </circle>
      <circle r={r} fill={color}>
        <animateMotion dur={`${dur}s`} begin={`${begin}s`} repeatCount="indefinite" path={path} />
      </circle>
    </g>
  );
}

const AGENTS = [
  { key: "research" as const, icon: Microscope, name: "Research", sub: "issue tree · evidence" },
  { key: "strategy" as const, icon: PenTool, name: "Strategy", sub: "storyline · slides" },
  { key: "qa" as const, icon: ShieldCheck, name: "Engagement Lead", sub: "quality gates · critique" },
];

const CONTRACTS = [
  { x: 280, y: 52, text: "Claims[] · verified quotes", color: AGENT_COLOR.research },
  { x: 470, y: 268, text: "Slides · fact keys only", color: AGENT_COLOR.strategy },
  { x: 92, y: 268, text: "Issues → owning agent", color: AGENT_COLOR.qa },
];

/** `gates`: size of the gate catalogue from the API; one dot per gate around the core. */
export function HeroOrbit({ gates: count = 14 }: { gates?: number }) {
  const gates = Array.from({ length: count }, (_, i) => {
    const a = (i / count) * Math.PI * 2 - Math.PI / 2;
    // Rounded: server and browser Math differ in the last digit, which breaks hydration.
    return { x: +(P.core.x + Math.cos(a) * 92).toFixed(2), y: +(P.core.y + Math.sin(a) * 92).toFixed(2) };
  });

  return (
    <div className="relative mx-auto aspect-[560/460] w-full max-w-[560px] select-none">
      <svg viewBox={`0 0 ${W} ${H}`} className="absolute inset-0 size-full overflow-visible">
        <defs>
          <filter id="blur" x="-100%" y="-100%" width="300%" height="300%">
            <feGaussianBlur stdDeviation="4" />
          </filter>
          <radialGradient id="core-glow">
            <stop offset="0%" stopColor="#f0663a" stopOpacity="0.35" />
            <stop offset="100%" stopColor="#f0663a" stopOpacity="0" />
          </radialGradient>
          <linearGradient id="g-rs" x1="0" x2="1">
            <stop offset="0%" stopColor={AGENT_COLOR.research} />
            <stop offset="100%" stopColor={AGENT_COLOR.strategy} />
          </linearGradient>
          <linearGradient id="g-sq" x1="1" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={AGENT_COLOR.strategy} />
            <stop offset="100%" stopColor={AGENT_COLOR.qa} />
          </linearGradient>
          <linearGradient id="g-qr" x1="1" y1="1" x2="0" y2="0">
            <stop offset="0%" stopColor={AGENT_COLOR.qa} />
            <stop offset="100%" stopColor={AGENT_COLOR.research} />
          </linearGradient>
        </defs>

        {/* Hand-off paths */}
        <path d={PATHS.rs} fill="none" stroke="url(#g-rs)" strokeOpacity={0.45} strokeWidth={1.5} />
        <path d={PATHS.sq} fill="none" stroke="url(#g-sq)" strokeOpacity={0.45} strokeWidth={1.5} />
        <path d={PATHS.qr} fill="none" stroke="url(#g-qr)" strokeOpacity={0.35} strokeWidth={1.5} strokeDasharray="4 6">
          <animate attributeName="stroke-dashoffset" from="0" to="-20" dur="1.2s" repeatCount="indefinite" />
        </path>
        <path d={PATHS.qs} fill="none" stroke={AGENT_COLOR.qa} strokeOpacity={0.18} strokeWidth={1} strokeDasharray="2 6" />

        {/* Spokes into the deck */}
        {(["research", "strategy", "qa"] as const).map((k) => (
          <line
            key={k}
            x1={P[k].x}
            y1={P[k].y}
            x2={P.core.x}
            y2={P.core.y}
            stroke={AGENT_COLOR[k]}
            strokeOpacity={0.12}
            strokeDasharray="1 5"
          />
        ))}

        {/* Core: glow, orbit and the quality gates lighting up in turn */}
        <circle cx={P.core.x} cy={P.core.y} r={130} fill="url(#core-glow)" />
        <g style={{ transformOrigin: `${P.core.x}px ${P.core.y}px` }} className="animate-spin-slow">
          <circle cx={P.core.x} cy={P.core.y} r={72} fill="none" stroke="white" strokeOpacity={0.08} strokeDasharray="2 8" />
        </g>
        <circle cx={P.core.x} cy={P.core.y} r={92} fill="none" stroke="white" strokeOpacity={0.05} />
        {gates.map((g, i) => (
          <circle key={i} cx={g.x} cy={g.y} r={3} fill="#34d399" opacity={0.15}>
            <animate
              attributeName="opacity"
              values="0.15;1;1;0.15"
              keyTimes="0;0.08;0.85;1"
              dur="7s"
              begin={`${i * 0.25}s`}
              repeatCount="indefinite"
            />
          </circle>
        ))}

        {/* Packets in flight */}
        <Packet path={PATHS.rs} color={AGENT_COLOR.research} dur={3.2} begin={0} />
        <Packet path={PATHS.rs} color={AGENT_COLOR.research} dur={3.2} begin={1.6} r={2.5} />
        <Packet path={PATHS.sq} color={AGENT_COLOR.strategy} dur={3.4} begin={0.8} />
        <Packet path={PATHS.sq} color={AGENT_COLOR.strategy} dur={3.4} begin={2.5} r={2.5} />
        <Packet path={PATHS.qr} color={AGENT_COLOR.qa} dur={4.2} begin={1.2} />
        <Packet path={PATHS.qs} color={AGENT_COLOR.qa} dur={3.8} begin={3} r={2.5} />
      </svg>

      {/* The deck being assembled */}
      <div className="absolute -translate-x-1/2 -translate-y-1/2" style={pct(P.core.x, P.core.y)}>
        <div className="relative h-[clamp(52px,13vw,74px)] w-[clamp(88px,22vw,126px)]">
          {[2, 1, 0].map((i) => (
            <motion.div
              key={i}
              className="absolute inset-0 rounded-md border border-white/15 bg-raised shadow-xl"
              style={{ zIndex: 3 - i }}
              animate={{ x: i * 7, y: -i * 7, opacity: 1 - i * 0.3 }}
              transition={{ duration: 0.8 }}
            >
              {i === 0 && (
                <div className="flex h-full flex-col gap-1 p-2">
                  <div className="h-1.5 w-3/4 rounded-full bg-white/70" />
                  <div className="mt-1 flex flex-1 gap-1.5">
                    <div className="flex flex-1 items-end gap-[3px] rounded-sm bg-white/[0.04] p-1">
                      {[40, 65, 50, 85, 70].map((h, k) => (
                        <motion.div
                          key={k}
                          className="flex-1 rounded-[1px] bg-brand/80"
                          animate={{ height: [`${h * 0.4}%`, `${h}%`, `${h * 0.4}%`] }}
                          transition={{ duration: 3.5, repeat: Infinity, delay: k * 0.18, ease: "easeInOut" }}
                        />
                      ))}
                    </div>
                    <div className="flex flex-1 flex-col gap-1 pt-0.5">
                      {[90, 70, 80, 55].map((w, k) => (
                        <div key={k} className="h-1 rounded-full bg-white/25" style={{ width: `${w}%` }} />
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </motion.div>
          ))}
        </div>
        <p className="mt-3 text-center font-mono text-[10px] uppercase tracking-[0.14em] text-muted">deck.pptx</p>
      </div>

      {/* Agents */}
      {AGENTS.map((a, i) => (
        <motion.div
          key={a.key}
          className="absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center"
          style={pct(P[a.key].x, P[a.key].y)}
          initial={{ opacity: 0, scale: 0.6 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ delay: 0.3 + i * 0.15, type: "spring", stiffness: 180, damping: 16 }}
        >
          <div className="relative">
            <motion.span
              className="absolute inset-0 rounded-2xl"
              style={{ boxShadow: `0 0 0 1px ${AGENT_COLOR[a.key]}` }}
              animate={{ scale: [1, 1.5], opacity: [0.6, 0] }}
              transition={{ duration: 2.4, repeat: Infinity, delay: i * 0.8, ease: "easeOut" }}
            />
            <div
              className="relative grid size-[clamp(44px,10vw,60px)] place-items-center rounded-2xl border bg-panel/90 backdrop-blur"
              style={{
                borderColor: `${AGENT_COLOR[a.key]}66`,
                boxShadow: `0 0 40px -8px ${AGENT_COLOR[a.key]}, inset 0 1px 0 color-mix(in oklab, var(--color-white) 8%, transparent)`,
              }}
            >
              <a.icon className="size-[45%]" style={{ color: AGENT_COLOR[a.key] }} />
            </div>
          </div>
          <p className="mt-2 whitespace-nowrap text-[12px] font-medium">{a.name}</p>
          <p className="whitespace-nowrap font-mono text-[10px] text-faint">{a.sub}</p>
        </motion.div>
      ))}

      {/* Typed contracts on each hand-off */}
      {CONTRACTS.map((c, i) => (
        <motion.span
          key={c.text}
          className="absolute hidden -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-full border bg-ink/80 px-2 py-0.5 font-mono text-[10px] backdrop-blur sm:block"
          style={{ ...pct(c.x, c.y), borderColor: `${c.color}40`, color: c.color }}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 1 + i * 0.2 }}
        >
          {c.text}
        </motion.span>
      ))}
    </div>
  );
}
