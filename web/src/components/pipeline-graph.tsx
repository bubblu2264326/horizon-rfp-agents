"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  BackgroundVariant,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
  useNodesInitialized,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { motion } from "motion/react";
import { Check, LoaderCircle, TriangleAlert } from "lucide-react";
import { api, type Agent } from "@/lib/api";
import { NODE_BLURB, NODE_LABEL, type NodeInfo } from "@/lib/run-stream";
import { AGENT_COLOR, cn } from "@/lib/ui";

// Hand-tuned layout: the main line runs left to right, the two loops sit underneath it.
const POS: Record<string, { x: number; y: number }> = {
  intake: { x: 0, y: 0 },
  research: { x: 250, y: 0 },
  storyboard: { x: 500, y: 0 },
  skeleton_review: { x: 750, y: 0 },
  write_slides: { x: 1000, y: 0 },
  qa: { x: 1250, y: 0 },
  finalize: { x: 1500, y: 0 },
  research_address: { x: 1000, y: 190 },
  revise: { x: 1250, y: 190 },
};

// Which handles each edge uses, so loops curve below the main line instead of overlapping it.
const HANDLES: Record<string, [string, string]> = {
  "skeleton_review>storyboard": ["bs", "bt"],
  "qa>research_address": ["bs", "tt"],
  "qa>revise": ["bs", "tt"],
  "revise>qa": ["ts", "bt"],
};

type FlowData = { id: string; agent: Agent; info?: NodeInfo; active: boolean };

function StepNode({ data }: NodeProps<Node<FlowData>>) {
  const { id, agent, info, active } = data;
  const color = AGENT_COLOR[agent];
  const state = info?.state ?? "idle";
  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      className={cn(
        "relative w-[200px] rounded-xl border px-3.5 py-3 backdrop-blur transition-colors duration-500",
        state === "idle" && "border-line bg-panel/80",
        state === "running" && "bg-raised",
        state === "done" && "border-line-strong bg-raised/90",
        state === "error" && "border-fail/60 bg-fail/5",
      )}
      style={
        active
          ? ({
              borderColor: color,
              ["--ring" as string]: `${color}66`,
            } as React.CSSProperties)
          : undefined
      }
    >
      {active && (
        <span className="pointer-events-none absolute inset-0 rounded-xl animate-pulse-ring" />
      )}
      <Handle type="target" position={Position.Left} id="l" />
      <Handle type="source" position={Position.Right} id="r" />
      <Handle
        type="target"
        position={Position.Bottom}
        id="bt"
        style={{ left: "32%" }}
      />
      <Handle
        type="source"
        position={Position.Bottom}
        id="bs"
        style={{ left: "68%" }}
      />
      <Handle
        type="target"
        position={Position.Top}
        id="tt"
        style={{ left: "50%" }}
      />
      <Handle
        type="source"
        position={Position.Top}
        id="ts"
        style={{ left: "68%" }}
      />
      <div className="flex items-center gap-2">
        <span
          className="size-2 rounded-full"
          style={{ background: color, boxShadow: `0 0 12px ${color}` }}
        />
        <span
          className={cn(
            "text-[13px] font-medium",
            active ? "shimmer-text" : "text-fg",
          )}
        >
          {NODE_LABEL[id] ?? id}
        </span>
        <span className="ml-auto flex items-center gap-1.5">
          {(info?.visits ?? 0) > 1 && (
            <span className="rounded-full bg-white/5 px-1.5 font-mono text-[10px] text-muted">
              ×{info!.visits}
            </span>
          )}
          {state === "running" && (
            <LoaderCircle className="size-3.5 animate-spin" style={{ color }} />
          )}
          {state === "done" && <Check className="size-3.5 text-pass" />}
          {state === "error" && (
            <TriangleAlert className="size-3.5 text-fail" />
          )}
        </span>
      </div>
      <p className="mt-1.5 text-[11px] leading-snug text-muted">
        {NODE_BLURB[id]}
      </p>
      {info?.lastDuration != null && (
        <p className="mt-1.5 font-mono text-[10px] text-faint">
          {info.lastDuration.toFixed(1)}s
        </p>
      )}
    </motion.div>
  );
}

const nodeTypes = { step: StepNode };

/** Fit the view once React Flow has measured the nodes (fitView on mount runs before that). */
function FitOnReady() {
  const ready = useNodesInitialized();
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (ready) fitView({ padding: 0.08 });
  }, [ready, fitView]);
  return null;
}

export function PipelineGraph({
  nodes: info = {},
  active = null,
  className,
}: {
  nodes?: Record<string, NodeInfo>;
  active?: string | null;
  className?: string;
}) {
  const [topo, setTopo] = useState<Awaited<
    ReturnType<typeof api.graph>
  > | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const flow = useRef<ReactFlowInstance<Node<FlowData>, Edge> | null>(null);
  useEffect(() => {
    api
      .graph()
      .then(setTopo)
      .catch(() => setTopo(null));
  }, []);
  // Keep the whole graph in frame as the layout around it changes size.
  useEffect(() => {
    if (!box.current) return;
    const ro = new ResizeObserver(() =>
      flow.current?.fitView({ padding: 0.08, duration: 300 }),
    );
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);

  const { nodes, edges } = useMemo(() => {
    if (!topo) return { nodes: [] as Node<FlowData>[], edges: [] as Edge[] };
    const nodes: Node<FlowData>[] = topo.nodes.map((n) => ({
      id: n.id,
      type: "step",
      position: POS[n.id] ?? { x: 0, y: 0 },
      data: {
        id: n.id,
        agent: n.agent,
        info: info[n.id],
        active: active === n.id,
      },
      draggable: false,
    }));
    const edges: Edge[] = topo.edges.map((e) => {
      const key = `${e.source}>${e.target}`;
      const [sh, th] = HANDLES[key] ?? ["r", "l"];
      const travelled =
        (info[e.source]?.state === "done" ||
          info[e.source]?.state === "running") &&
        (info[e.target]?.visits ?? 0) > 0;
      const live = active === e.target && info[e.source]?.state === "done";
      const color = live
        ? "#f0663a"
        : travelled
          ? "color-mix(in oklab, var(--color-white) 38%, transparent)"
          : "color-mix(in oklab, var(--color-white) 12%, transparent)";
      return {
        id: key,
        source: e.source,
        target: e.target,
        sourceHandle: sh,
        targetHandle: th,
        type: HANDLES[key] ? "smoothstep" : "default",
        animated: live,
        style: {
          stroke: color,
          strokeWidth: live ? 2 : 1.5,
          strokeDasharray: e.conditional && !live ? "4 4" : undefined,
        },
        label:
          e.conditional && e.source === "qa"
            ? e.target === "finalize"
              ? "pass / cap"
              : undefined
            : undefined,
        labelStyle: { fill: "var(--color-muted)", fontSize: 10 },
        labelBgStyle: { fill: "var(--color-ink)" },
      };
    });
    return { nodes, edges };
  }, [topo, info, active]);

  return (
    // On phones the graph keeps a readable width and scrolls sideways instead of shrinking to fit.
    <div className="-mx-1 overflow-x-auto px-1 [scrollbar-width:none]">
      <div
        ref={box}
        className={cn(
          "h-[240px] w-full min-w-[820px] md:min-w-0 lg:h-[280px]",
          className,
        )}
      >
        {topo && (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.08 }}
            onInit={(inst) => {
              flow.current = inst;
              setTimeout(() => inst.fitView({ padding: 0.08 }), 60);
            }}
            proOptions={{ hideAttribution: true }}
            minZoom={0.2}
            nodesConnectable={false}
            zoomOnScroll={false}
            panOnScroll={false}
            preventScrolling={false}
            style={{ background: "transparent" }}
          >
            <FitOnReady />
            <Background
              variant={BackgroundVariant.Dots}
              gap={22}
              size={1}
              color="color-mix(in oklab, var(--color-white) 6%, transparent)"
            />
          </ReactFlow>
        )}
      </div>
    </div>
  );
}
