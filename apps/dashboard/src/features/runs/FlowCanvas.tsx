import { useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  BaseEdge,
  Controls,
  getBezierPath,
  Handle,
  Panel,
  Position,
  ReactFlow,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/style.css";
import { GitBranch, Move } from "lucide-react";
import { terminal, type ActionsJob } from "../../api/ci";
import { Dot } from "./JobActivity";
import { duration, elapsed, eta } from "./timing";
import {
  columns,
  jobEstimate,
  trigger,
  type ActionsRun,
  type Stage,
} from "./graph";

const WIDTH = 184;
const HEIGHT = 58;
const START = "start";
const EDGE = 26;
const FIT = { padding: EDGE, minZoom: 0.4, maxZoom: 1.1 };
/** Any smaller and the text is hard to read. */
const READABLE = 0.62;

type StageNode = Node<
  {
    stage: Stage;
    vertical: boolean;
    chosen: boolean;
    last: boolean;
    spent: number | null;
    estimate: number | null;
    select: (job: ActionsJob) => void;
  },
  "stage"
>;
type StartNode = Node<
  { title: string; branch: string; vertical: boolean },
  "start"
>;
type Link = Edge<{ state: "done" | "running" | "waiting" }, "link">;

function note({ stage, spent, estimate }: StageNode["data"]) {
  const time = spent === null ? "" : duration(spent);
  switch (stage.status) {
    case "running":
      return (
        time + (estimate === null ? " so far" : " · " + eta(estimate, spent))
      );
    case "queued":
      return "Waiting for a runner";
    case "waiting":
      return "Not started";
    case "blocked":
      return "Not picked up";
    case "succeeded":
      return time || "Done";
    case "skipped":
      return "Skipped";
    default:
      return (
        stage.status.charAt(0).toUpperCase() +
        stage.status.slice(1).replaceAll("_", " ") +
        (time ? " · " + time : "")
      );
  }
}

function StageBox({ data }: NodeProps<StageNode>) {
  const { stage, vertical, chosen, last, spent, estimate } = data;
  const { job } = stage;
  const text = note(data);
  return (
    <>
      <Handle
        type="target"
        isConnectable={false}
        position={vertical ? Position.Top : Position.Left}
      />
      <button
        className="flow-stage"
        data-state={stage.status}
        aria-pressed={chosen}
        aria-label={stage.name + ", " + stage.status + ". " + text}
        title={stage.name}
        disabled={!job}
        onClick={() => job && data.select(job)}
      >
        <Dot status={stage.status} />
        <span>
          <strong>{stage.name}</strong>
          <small>{text}</small>
        </span>
        {stage.status === "running" && (
          <i
            className="flow-progress"
            data-unknown={estimate === null || undefined}
            style={
              estimate
                ? { width: Math.min(96, (100 * (spent ?? 0)) / estimate) + "%" }
                : undefined
            }
          />
        )}
      </button>
      {!last && (
        <Handle
          type="source"
          isConnectable={false}
          position={vertical ? Position.Bottom : Position.Right}
        />
      )}
    </>
  );
}

function StartBox({ data }: NodeProps<StartNode>) {
  return (
    <div className="flow-stage start">
      <GitBranch size={17} />
      <span>
        <strong>{data.title}</strong>
        <small title={data.branch}>{data.branch}</small>
      </span>
      <Handle
        type="source"
        isConnectable={false}
        position={data.vertical ? Position.Bottom : Position.Right}
      />
    </div>
  );
}

function LinkLine({ data, ...edge }: EdgeProps<Link>) {
  const [path] = getBezierPath(edge);
  return (
    <>
      <BaseEdge path={path} className={"link " + data?.state} />
      {data?.state === "running" && (
        <path className="spark" d={path} pathLength={100} />
      )}
    </>
  );
}

// React Flow needs these to keep one identity between renders.
const nodeTypes = { stage: StageBox, start: StartBox };
const edgeTypes = { link: LinkLine };

/** Place each column, across or down, and centre the shorter ones. */
function arrange(all: Stage[], vertical: boolean) {
  const [along, across] = vertical
    ? [HEIGHT + 48, WIDTH + 14]
    : [WIDTH + 56, HEIGHT + 20];
  const found = columns(all);
  const most = Math.max(1, ...found.map((c) => c.length));
  const at = (depth: number, row: number, rows: number) => {
    const main = depth * along;
    const side = (row + (most - rows) / 2) * across;
    return vertical ? { x: side, y: main } : { x: main, y: side };
  };
  const places = new Map([[START, at(0, 0, 1)]]);
  found.forEach((column, i) =>
    column.forEach((s, row) =>
      places.set(s.key, at(i + 1, row, column.length)),
    ),
  );
  const long = found.length * along + (vertical ? HEIGHT : WIDTH);
  const wide = (most - 1) * across + (vertical ? WIDTH : HEIGHT);
  return {
    places,
    width: vertical ? wide : long,
    height: vertical ? long : wide,
  };
}

/**
 * Show everything again when the shape or the space changes, not on each tick.
 * In a small space, show the chosen stage at a readable size instead.
 */
function Refit({ shape, focus }: { shape: string; focus?: string }) {
  const { fitView } = useReactFlow();
  // The canvas starts by showing everything, so a stage chosen before that counts as new.
  const seen = useRef<{ shape: string; focus?: string }>({ shape });
  useEffect(() => {
    const before = seen.current;
    seen.current = { shape, focus };
    // Closing a stage leaves the view where it is.
    if (before.shape === shape && (!focus || before.focus === focus)) return;
    const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    const frame = requestAnimationFrame(
      () =>
        void fitView({
          ...FIT,
          ...(focus && { nodes: [{ id: focus }], minZoom: 0.8, maxZoom: 0.8 }),
          duration: smooth ? 350 : 0,
        }),
    );
    return () => cancelAnimationFrame(frame);
  }, [shape, focus, fitView]);
  return null;
}

export function FlowCanvas({
  run,
  all,
  jobs,
  now,
  chosen,
  select,
}: {
  run: ActionsRun;
  all: Stage[];
  /** Recent jobs, used to estimate times. */
  jobs: ActionsJob[];
  now: number;
  chosen: number | null;
  select: (job: ActionsJob) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const watch = new ResizeObserver(() =>
      setSize({ w: el.clientWidth, h: el.clientHeight }),
    );
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const layout = useMemo(() => {
    const options = [false, true].map((vertical) => {
      const found = arrange(all, vertical);
      const zoom = size
        ? Math.min(
            1,
            (size.w - 2 * EDGE) / found.width,
            (size.h - 2 * EDGE) / found.height,
          )
        : 1;
      return { ...found, vertical, zoom };
    });
    // Across reads better, so going down has to be clearly larger.
    return options[1].zoom > options[0].zoom * 1.15 ? options[1] : options[0];
  }, [all, size]);

  const { vertical, places, zoom } = layout;
  const parents = new Set(all.flatMap((s) => s.needs));
  const nodes: (StageNode | StartNode)[] = [
    {
      id: START,
      type: "start",
      position: places.get(START)!,
      width: WIDTH,
      height: HEIGHT,
      data: { title: trigger(run.event), branch: run.branch, vertical },
    },
    ...all.map((stage): StageNode => {
      const { job } = stage;
      return {
        id: stage.key,
        type: "stage",
        position: places.get(stage.key)!,
        width: WIDTH,
        height: HEIGHT,
        // React Flow turns clicks off for boxes it cannot select or drag.
        style: { pointerEvents: "all" },
        data: {
          stage,
          vertical,
          select,
          chosen: job !== null && job.id === chosen,
          last: !parents.has(stage.key),
          spent: job && elapsed(job, now),
          estimate:
            job && stage.status === "running" ? jobEstimate(job, jobs) : null,
        },
      };
    }),
  ];
  const edges = all.flatMap((stage) =>
    (stage.needs.length ? stage.needs : [START]).map((source): Link => ({
      id: source + ">" + stage.key,
      type: "link",
      source,
      target: stage.key,
      data: {
        state:
          stage.status === "running"
            ? "running"
            : terminal(stage.status) && stage.status !== "skipped"
              ? "done"
              : "waiting",
      },
    })),
  );
  const shape = [
    run.id,
    vertical,
    size?.w,
    size?.h,
    ...all.map((s) => s.name + s.needs.length),
  ].join("|");
  return (
    <div className="canvas" ref={box} role="group" aria-label="Workflow graph">
      {size && (
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          fitView
          fitViewOptions={FIT}
          minZoom={0.25}
          maxZoom={2}
          nodesDraggable={false}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
        >
          <Background gap={22} size={1.6} />
          <Controls showInteractive={false} fitViewOptions={FIT} />
          <Panel position="top-right" className="canvas-hint">
            <Move size={12} aria-hidden="true" /> Drag to move, scroll to zoom
          </Panel>
          <Refit
            shape={shape}
            focus={zoom < READABLE && chosen ? String(chosen) : undefined}
          />
        </ReactFlow>
      )}
    </div>
  );
}
