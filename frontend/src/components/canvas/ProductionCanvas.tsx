"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow,
  ReactFlowProvider, type Connection, type Edge, type Node, type OnEdgesChange,
  SelectionMode, type NodeProps, type NodeTypes, useNodesState, useReactFlow,
} from "@xyflow/react";
import { Copy, Download, History, Plus, StickyNote, Trash2, Upload, X } from "lucide-react";
import {
  buildGeneratorGroup, GeneratorGroupPanel, parseGeneratorGroup,
  type GeneratorGroupConfig, type GeneratorGroupKind,
} from "@/components/canvas/GeneratorGroupPanel";
import { DirectorTemplateControls } from "@/components/canvas/DirectorTemplateControls";
import {
  controlProductionNodeRun, fetchCanvasState, fetchProductionNodeRuns, fetchShots, runProductionNode, saveCanvasState,
  getTimeline, saveTimeline, updateShot,
  type AssetResponse, type CanvasGroup, type CanvasManualEdge,
  type CanvasPosition, type CanvasViewport, type ProductionGraph, type ProductionNode,
  type ProductionNodeKind, type ProductionNodeRunAction, type ProductionPort, type ProductionPortType,
  type ProductionRun, type TimelineClip, type TimelineState, type TimelineTrack,
  type ProjectCanvasState, type SceneResponse, type ShotResponse,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";

type NodeData = {
  kind: "asset" | "scene" | "shot" | "note" | "graph";
  title: string;
  subtitle?: string;
  description?: string | null;
  status?: string;
  noteId?: string;
  productionNodeId?: string;
  productionKind?: ProductionNodeKind;
  graphInputs?: ProductionPort[];
  graphOutputs?: ProductionPort[];
  latestRun?: ProductionRun;
  source?: "project" | "manual";
  sceneId?: string | null;
  text?: string;
  onOpen?: () => void;
  onGraphOpen?: () => void;
  onRun?: (scope: "single" | "downstream") => void;
  onRunAction?: (action: ProductionNodeRunAction) => void;
  onHistoryOpen?: () => void;
  onNoteChange?: (id: string, text: string) => void;
  onDeleteNote?: (id: string) => void;
};
type CanvasNode = Node<NodeData, "production">;
type Props = {
  projectId: string;
  active: boolean;
  assets: AssetResponse[];
  scenes: SceneResponse[];
  shots: ShotResponse[];
  onOpenNode: (kind: "asset" | "scene" | "shot", id: string, sceneId?: string | null) => void;
  onDirtyChange?: (dirty: boolean) => void;
};

const EMPTY: ProjectCanvasState = {
  graph: { schema_version: 1, nodes: [], connections: [], runs: [], media_references: [] },
  positions: {}, notes: [], edges: [], groups: [], viewport: { x: 0, y: 0, zoom: 1 },
};

const GRAPH_NODE_KINDS: ProductionNodeKind[] = [
  "text", "screenplay", "asset", "image", "video", "audio", "timeline", "export",
];

const GRAPH_NODE_DEFINITIONS: Record<ProductionNodeKind, {
  label: string;
  description: string;
  inputs: ProductionPort[];
  outputs: ProductionPort[];
}> = {
  text: {
    label: "文本",
    description: "保存创意、提示词或其他文本输入。",
    inputs: [],
    outputs: [{ id: "text", name: "文本", type: "text", required: false, multiple: false }],
  },
  screenplay: {
    label: "剧本",
    description: "把文本整理为可继续处理的剧本或分镜计划。",
    inputs: [{ id: "text", name: "文本", type: "text", required: true, multiple: false }],
    outputs: [{ id: "screenplay", name: "剧本", type: "screenplay", required: false, multiple: false }],
  },
  asset: {
    label: "素材",
    description: "引用角色、场景、道具和其他项目资产。",
    inputs: [],
    outputs: [{ id: "asset", name: "资产", type: "asset", required: false, multiple: true }],
  },
  image: {
    label: "图片生成",
    description: "为图片生成器保留提示词、参考素材和参数。",
    inputs: [
      { id: "prompt", name: "提示词", type: "text", required: true, multiple: false },
      { id: "reference", name: "参考素材", type: "asset", required: false, multiple: true },
      { id: "parameters", name: "参数", type: "parameters", required: false, multiple: false },
    ],
    outputs: [{ id: "image", name: "图片", type: "image", required: false, multiple: true }],
  },
  video: {
    label: "视频生成",
    description: "为视频生成器保留首帧、提示词和镜头参数。",
    inputs: [
      { id: "image", name: "首帧", type: "image", required: false, multiple: false },
      { id: "prompt", name: "提示词", type: "text", required: true, multiple: false },
      { id: "reference", name: "参考素材", type: "asset", required: false, multiple: true },
      { id: "parameters", name: "参数", type: "parameters", required: false, multiple: false },
    ],
    outputs: [{ id: "video", name: "视频", type: "video", required: false, multiple: true }],
  },
  audio: {
    label: "音频生成",
    description: "为对白、配乐或音效生成器保留文本和参数。",
    inputs: [
      { id: "text", name: "文本", type: "text", required: true, multiple: false },
      { id: "parameters", name: "参数", type: "parameters", required: false, multiple: false },
    ],
    outputs: [{ id: "audio", name: "音频", type: "audio", required: false, multiple: true }],
  },
  timeline: {
    label: "时间线",
    description: "汇总视频和音频片段，准备剪辑或预览。",
    inputs: [
      { id: "video", name: "视频", type: "video", required: false, multiple: true },
      { id: "audio", name: "音频", type: "audio", required: false, multiple: true },
    ],
    outputs: [{ id: "timeline", name: "时间线", type: "video", required: false, multiple: false }],
  },
  export: {
    label: "导出",
    description: "把已确认的时间线或媒体结果交给导出流程。",
    inputs: [
      { id: "timeline", name: "时间线", type: "video", required: true, multiple: false },
      { id: "audio", name: "音频", type: "audio", required: false, multiple: true },
    ],
    outputs: [],
  },
};

const PORT_TYPES: ProductionPortType[] = [
  "text", "screenplay", "asset", "image", "video", "audio", "shot_plan", "parameters",
];

function createId(prefix: string): string {
  const suffix = typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  return `${prefix}-${suffix}`;
}

function clonePorts(ports: ProductionPort[]): ProductionPort[] {
  return ports.map((port) => ({ ...port }));
}

function createGraphNode(kind: ProductionNodeKind, id = createId("node")): ProductionNode {
  const definition = GRAPH_NODE_DEFINITIONS[kind];
  return {
    id,
    kind,
    title: definition.label,
    config: {},
    inputs: clonePorts(definition.inputs),
    outputs: clonePorts(definition.outputs),
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isProductionNodeKind(value: unknown): value is ProductionNodeKind {
  return typeof value === "string" && GRAPH_NODE_KINDS.includes(value as ProductionNodeKind);
}

function isPortType(value: unknown): value is ProductionPortType {
  return typeof value === "string" && PORT_TYPES.includes(value as ProductionPortType);
}

function parsePorts(value: unknown, fallback: ProductionPort[]): ProductionPort[] {
  if (!Array.isArray(value)) return clonePorts(fallback);
  const ports = value.flatMap((item, index) => {
    if (!isRecord(item) || typeof item.id !== "string" || typeof item.name !== "string" || !isPortType(item.type)) {
      return [];
    }
    return [{
      id: item.id.trim() || `port-${index + 1}`,
      name: item.name.trim() || `端口 ${index + 1}`,
      type: item.type,
      required: item.required === true,
      multiple: item.multiple === true,
    }];
  });
  return ports.length ? ports : clonePorts(fallback);
}

function graphNodeFromImport(value: unknown): { node: ProductionNode; originalId: string } | null {
  if (!isRecord(value) || typeof value.id !== "string" || !isProductionNodeKind(value.kind)) return null;
  const definition = GRAPH_NODE_DEFINITIONS[value.kind];
  return {
    originalId: value.id,
    node: {
      id: createId("node"),
      kind: value.kind,
      title: typeof value.title === "string" && value.title.trim() ? value.title.trim() : definition.label,
      config: isRecord(value.config) ? value.config : {},
      inputs: parsePorts(value.inputs, definition.inputs),
      outputs: parsePorts(value.outputs, definition.outputs),
    },
  };
}

function arePortTypesCompatible(source: ProductionPortType, target: ProductionPortType): boolean {
  const compatible: Record<ProductionPortType, ProductionPortType[]> = {
    text: ["text"],
    screenplay: ["screenplay", "shot_plan"],
    asset: ["asset"],
    image: ["image"],
    video: ["video"],
    audio: ["audio"],
    shot_plan: ["shot_plan"],
    parameters: ["parameters"],
  };
  return compatible[source].includes(target);
}

function runStatusLabel(status: ProductionRun["status"]): string {
  return {
    queued: "排队中",
    running: "运行中",
    paused: "已暂停",
    succeeded: "已完成",
    failed: "失败",
    cancelled: "已停止",
    skipped: "已跳过",
  }[status];
}

function formatRunTime(value: string): string {
  if (!value) return "时间未知";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("zh-CN", { hour12: false });
}

function formatRunDuration(value: number | null): string {
  if (value === null || value === undefined) return "未完成";
  if (value < 1_000) return `${value} ms`;
  return `${(value / 1_000).toFixed(value < 10_000 ? 2 : 1)} s`;
}

function canOpenRunReference(reference: string): boolean {
  return reference.startsWith("/") || reference.startsWith("http://")
    || reference.startsWith("https://") || reference.startsWith("file:");
}

function timelineClipDuration(clip: TimelineClip): number {
  if (typeof clip.trimOutSeconds === "number" && clip.trimOutSeconds > (clip.trimInSeconds || 0)) {
    return clip.trimOutSeconds - (clip.trimInSeconds || 0);
  }
  return typeof clip.mediaDurationSeconds === "number" && clip.mediaDurationSeconds > 0
    ? clip.mediaDurationSeconds
    : 5;
}

function appendCanvasOutputToTimeline(
  timeline: TimelineState,
  sourceType: string,
  sourceId: string,
  name: string,
  sourceUrl: string,
  durationSeconds: number,
): TimelineState {
  const trackType = sourceType === "audio" ? "audio" : "video";
  const currentTracks = trackType === "audio" ? timeline.audioTracks : timeline.videoTracks;
  const fallbackTrack: TimelineTrack = trackType === "audio"
    ? { id: "a1", name: "A1", type: "audio", clips: [], volume: 1 }
    : { id: "v1", name: "V1", type: "video", clips: [] };
  const tracks = currentTracks.length ? currentTracks : [fallbackTrack];
  const lastClipEnd = tracks.flatMap((track) => track.clips).reduce(
    (max, clip) => Math.max(max, clip.startTime + timelineClipDuration(clip)),
    0,
  );
  const clip: TimelineClip = {
    id: `canvas-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    sourceType,
    sourceId,
    name,
    sourceUrl,
    trimInSeconds: 0,
    trimOutSeconds: durationSeconds,
    startTime: lastClipEnd,
    mediaDurationSeconds: durationSeconds,
  };
  const updatedTracks = tracks.map((track, index) => index === 0
    ? { ...track, clips: [...track.clips, clip] }
    : track);
  return trackType === "audio"
    ? { ...timeline, audioTracks: updatedTracks }
    : { ...timeline, videoTracks: updatedTracks };
}

function outputKindForNode(node: ProductionNode | null): "image" | "video" | "audio" | null {
  if (!node) return null;
  if (node.kind === "image") return "image";
  if (node.kind === "video") return "video";
  if (node.kind === "audio") return "audio";
  return null;
}

function ProductionNodeView({ data, selected }: NodeProps<CanvasNode>) {
  const note = data.kind === "note";
  const graph = data.kind === "graph";
  const run = data.latestRun;
  const label = graph
    ? GRAPH_NODE_DEFINITIONS[data.productionKind || "text"].label
    : data.kind === "asset" ? "素材" : data.kind === "scene" ? "场景" : data.kind === "shot" ? "镜头" : "便笺";
  return (
    <div
      onDoubleClick={note ? undefined : graph ? data.onGraphOpen : data.onOpen}
      className={"relative min-w-[220px] max-w-[280px] rounded-xl border bg-studio-panel shadow-xl " +
        (selected ? "border-studio-accent ring-2 ring-studio-accent/20 " : "border-studio-border ") +
        (note ? "w-[260px] border-amber-400/40 bg-amber-950/30" : graph ? "border-cyan-400/40" : "")}
    >
      {!graph && <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-2 !border-studio-bg !bg-studio-accent" />}
      {note ? (
        <>
          <div className="flex items-center gap-2 border-b border-amber-200/10 px-3 py-2">
            <StickyNote className="h-3.5 w-3.5 text-amber-300" />
            <span className="flex-1 text-[10px] font-semibold uppercase tracking-wider text-amber-200">{label}</span>
            <button type="button" className="nodrag nopan rounded p-1 text-amber-100/50 hover:bg-white/10 hover:text-red-300"
              title="删除便笺" onClick={(event) => { event.stopPropagation(); if (data.noteId) data.onDeleteNote?.(data.noteId); }}>
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
          <textarea className="nodrag nowheel min-h-28 w-full resize-y bg-transparent px-3 py-2 text-xs leading-5 text-studio-text outline-none placeholder:text-studio-muted/50"
            placeholder="写下制作备注…" value={data.text || ""}
            onChange={(event) => { if (data.noteId) data.onNoteChange?.(data.noteId, event.target.value); }} />
        </>
      ) : graph ? (
        <div className="p-3">
          <div className="mb-1 flex items-center gap-2">
            <span className="rounded bg-cyan-400/10 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-cyan-300">工作节点</span>
            <span className="ml-auto text-[9px] text-studio-muted">{data.productionKind}</span>
          </div>
          <h3 className="line-clamp-2 text-xs font-semibold text-studio-text">{data.title}</h3>
          {data.subtitle && <p className="mt-1 text-[10px] text-studio-muted">{data.subtitle}</p>}
          {data.description && <p className="mt-2 line-clamp-3 text-[10px] leading-4 text-studio-muted/80">{data.description}</p>}
          {run && (
            <div className="mt-2 rounded-md border border-cyan-400/20 bg-cyan-950/20 px-2 py-1.5 text-[10px]">
              <div className="flex items-center justify-between text-cyan-100">
                <span>{runStatusLabel(run.status)} · 第 {run.attempt} 次</span>
                <span>{run.progress}%</span>
              </div>
              <div className="mt-1 h-1 overflow-hidden rounded bg-studio-bg"><div className="h-full bg-cyan-400 transition-all" style={{ width: `${run.progress}%` }} /></div>
              <div className="mt-1 flex items-center justify-between text-[9px] text-studio-muted">
                <span>耗时 {formatRunDuration(run.duration_ms)}</span>
                <span>{formatRunTime(run.updated_at)}</span>
              </div>
              {run.error && <p className="mt-1 line-clamp-2 text-red-300">{run.error}</p>}
            </div>
          )}
          {!!data.graphInputs?.length && (
            <div className="mt-3 border-t border-studio-border/60 pt-2">
              <p className="mb-1 text-[9px] uppercase tracking-wider text-studio-muted">输入端口</p>
              <div className="space-y-1">
                {data.graphInputs.map((port) => (
                  <div key={port.id} className="relative flex items-center justify-between rounded bg-studio-bg/60 px-2 py-1 text-[9px] text-studio-muted">
                    <Handle type="target" id={port.id} position={Position.Left} className="!h-2.5 !w-2.5 !border-2 !border-studio-bg !bg-cyan-300" style={{ top: "50%" }} />
                    <span>{port.name}{port.required ? " *" : ""}</span>
                    <span className="font-mono text-cyan-200/70">{port.type}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
          {!!data.graphOutputs?.length && (
            <div className="mt-2 border-t border-studio-border/60 pt-2">
              <p className="mb-1 text-[9px] uppercase tracking-wider text-studio-muted">输出端口</p>
              <div className="space-y-1">
                {data.graphOutputs.map((port) => (
                  <div key={port.id} className="relative flex items-center justify-between rounded bg-studio-bg/60 px-2 py-1 text-[9px] text-studio-muted">
                    <span>{port.name}</span>
                    <span className="font-mono text-cyan-200/70">{port.type}</span>
                    <Handle type="source" id={port.id} position={Position.Right} className="!h-2.5 !w-2.5 !border-2 !border-studio-bg !bg-cyan-300" style={{ top: "50%" }} />
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="nodrag nopan mt-3 flex flex-wrap gap-1.5">
            {(!run || ["succeeded", "skipped"].includes(run.status)) && (
              <button type="button" className="rounded-md bg-cyan-500/20 px-2 py-1 text-[10px] text-cyan-100 hover:bg-cyan-500/30"
                onClick={(event) => { event.stopPropagation(); data.onRun?.("single"); }}>运行</button>
            )}
            {(!run || ["succeeded", "skipped"].includes(run.status)) && (
              <button type="button" className="rounded-md border border-cyan-400/30 px-2 py-1 text-[10px] text-cyan-200 hover:border-cyan-300/60"
                onClick={(event) => { event.stopPropagation(); data.onRun?.("downstream"); }}>从此节点运行</button>
            )}
            {run?.status === "queued" || run?.status === "running" ? (
              <>
                <button type="button" className="rounded-md border border-amber-400/30 px-2 py-1 text-[10px] text-amber-200 hover:border-amber-300/60"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("pause"); }}>暂停</button>
                <button type="button" className="rounded-md border border-red-400/30 px-2 py-1 text-[10px] text-red-300 hover:border-red-300/60"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("stop"); }}>停止</button>
              </>
            ) : run?.status === "paused" ? (
              <>
                <button type="button" className="rounded-md bg-cyan-500/20 px-2 py-1 text-[10px] text-cyan-100 hover:bg-cyan-500/30"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("resume"); }}>继续</button>
                <button type="button" className="rounded-md border border-red-400/30 px-2 py-1 text-[10px] text-red-300 hover:border-red-300/60"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("stop"); }}>停止</button>
              </>
            ) : run?.status === "failed" || run?.status === "cancelled" ? (
              <>
                <button type="button" className="rounded-md bg-cyan-500/20 px-2 py-1 text-[10px] text-cyan-100 hover:bg-cyan-500/30"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("retry"); }}>重试</button>
                <button type="button" className="rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text"
                  onClick={(event) => { event.stopPropagation(); data.onRunAction?.("skip"); }}>跳过</button>
              </>
            ) : null}
            <button type="button" className="rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-cyan-400/50 hover:text-cyan-100"
              onClick={(event) => { event.stopPropagation(); data.onGraphOpen?.(); }}>编辑节点</button>
            <button type="button" className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-cyan-400/50 hover:text-cyan-100"
              onClick={(event) => { event.stopPropagation(); data.onHistoryOpen?.(); }}>
              <History className="h-3 w-3" />历史{run ? ` (${run.attempt})` : ""}
            </button>
          </div>
        </div>
      ) : (
        <div className="p-3">
          <div className="mb-1 flex items-center gap-2">
            <span className="rounded bg-studio-accent/10 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-studio-accent">{label}</span>
            {data.status && <span className="ml-auto text-[9px] text-studio-muted">{data.status}</span>}
          </div>
          <h3 className="line-clamp-2 text-xs font-semibold text-studio-text">{data.title}</h3>
          {data.subtitle && <p className="mt-1 text-[10px] text-studio-muted">{data.subtitle}</p>}
          {data.description && <p className="mt-2 line-clamp-3 text-[10px] leading-4 text-studio-muted/80">{data.description}</p>}
          <button type="button" className="nodrag nopan mt-3 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent"
            onClick={(event) => { event.stopPropagation(); data.onOpen?.(); }}>打开编辑</button>
        </div>
      )}
      {!graph && <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-2 !border-studio-bg !bg-studio-accent" />}
    </div>
  );
}

const nodeTypes: NodeTypes = { production: ProductionNodeView };

function CanvasInner({ projectId, assets, scenes, shots, onOpenNode, onDirtyChange }: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>([]);
  const [productionGraph, setProductionGraph] = useState<ProductionGraph>(EMPTY.graph);
  const [manualEdges, setManualEdges] = useState<CanvasManualEdge[]>([]);
  const [groups, setGroups] = useState<CanvasGroup[]>([]);
  const [viewport, setViewportState] = useState<CanvasViewport>(EMPTY.viewport);
  const [loaded, setLoaded] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [newGraphKind, setNewGraphKind] = useState<ProductionNodeKind>("text");
  const [selectedGraphNodeId, setSelectedGraphNodeId] = useState<string | null>(null);
  const [historyNodeId, setHistoryNodeId] = useState<string | null>(null);
  const [selectedHistoryRunId, setSelectedHistoryRunId] = useState<string | null>(null);
  const [downstreamKind, setDownstreamKind] = useState<ProductionNodeKind>("image");
  const [handoff, setHandoff] = useState<{ referenceId: string; mode: "shot" | "timeline" } | null>(null);
  const [handoffShotId, setHandoffShotId] = useState("");
  const [handoffBusy, setHandoffBusy] = useState(false);
  const [handoffMessage, setHandoffMessage] = useState("");
  const [draftTitle, setDraftTitle] = useState("");
  const [draftConfig, setDraftConfig] = useState("{}");
  const [editorError, setEditorError] = useState("");
  const [graphActionError, setGraphActionError] = useState("");
  const [showGeneratorGroupPicker, setShowGeneratorGroupPicker] = useState(false);
  const [generatorGroupKind, setGeneratorGroupKind] = useState<GeneratorGroupKind>("image");
  const [generatorGroupShotIds, setGeneratorGroupShotIds] = useState<string[]>([]);
  const [filterSceneId, setFilterSceneId] = useState("");
  const [filterKind, setFilterKind] = useState<"all" | NodeData["kind"]>("all");
  const [filterStatus, setFilterStatus] = useState<"all" | "active" | "failed" | "succeeded" | "none">("all");
  const [filterSource, setFilterSource] = useState<"all" | "project" | "manual">("all");
  const importInput = useRef<HTMLInputElement>(null);
  const saved = useRef<ProjectCanvasState>(EMPTY);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const saveRevision = useRef(0);
  const { setViewport, fitView } = useReactFlow();

  const updateGraph = useCallback((updater: (graph: ProductionGraph) => ProductionGraph) => {
    setProductionGraph((current) => {
      const next = updater(current);
      saved.current.graph = next;
      return next;
    });
  }, []);

  const applyRunResponse = useCallback((runs: ProductionRun[]) => {
    updateGraph((current) => {
      const byId = new Map(current.runs.map((run) => [run.id, run]));
      let changed = false;
      runs.forEach((run) => byId.set(run.id, run));
      runs.forEach((run) => {
        const previous = current.runs.find((item) => item.id === run.id);
        if (!previous || JSON.stringify(previous) !== JSON.stringify(run)) changed = true;
      });
      if (!changed && byId.size === current.runs.length) return current;
      return { ...current, runs: [...byId.values()] };
    });
  }, [updateGraph]);

  const runGraphNode = useCallback(async (nodeId: string, scope: "single" | "downstream") => {
    try {
      const response = await runProductionNode(projectId, nodeId, scope);
      applyRunResponse(response.runs);
      setGraphActionError("");
    } catch (error) {
      setGraphActionError(error instanceof Error ? error.message : "节点运行失败");
    }
  }, [applyRunResponse, projectId]);

  const controlGraphRun = useCallback(async (runId: string, action: ProductionNodeRunAction) => {
    try {
      const response = await controlProductionNodeRun(projectId, runId, action);
      applyRunResponse(response.runs);
      setGraphActionError("");
    } catch (error) {
      setGraphActionError(error instanceof Error ? error.message : "节点任务操作失败");
    }
  }, [applyRunResponse, projectId]);

  useEffect(() => {
    if (!loaded || !productionGraph.runs.some((run) => ["queued", "running"].includes(run.status))) return;
    let active = true;
    const refresh = async () => {
      try {
        const response = await fetchProductionNodeRuns(projectId);
        if (active) applyRunResponse(response.runs);
      } catch (error) {
        console.warn("Could not refresh production node history:", error);
      }
    };
    const timer = window.setInterval(() => { void refresh(); }, 1_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [applyRunResponse, loaded, productionGraph.runs, projectId]);

  const graphPosition = useCallback((): CanvasPosition => {
    const bounds = document.querySelector(".production-canvas-flow")?.getBoundingClientRect();
    return {
      x: ((bounds?.width || 1000) / 2 - viewport.x) / viewport.zoom,
      y: ((bounds?.height || 700) / 2 - viewport.y) / viewport.zoom,
    };
  }, [viewport]);

  const openGraphEditor = useCallback((nodeId: string) => {
    const node = productionGraph.nodes.find((item) => item.id === nodeId);
    if (!node) return;
    setSelectedGraphNodeId(node.id);
    setDraftTitle(node.title);
    setDraftConfig(JSON.stringify(node.config || {}, null, 2));
    setEditorError("");
  }, [productionGraph.nodes]);

  const addGraphNode = useCallback((kind: ProductionNodeKind) => {
    const node = createGraphNode(kind);
    const flowId = "graph:" + node.id;
    saved.current.positions = { ...saved.current.positions, [flowId]: graphPosition() };
    updateGraph((current) => ({ ...current, nodes: [...current.nodes, node] }));
    setSelectedGraphNodeId(node.id);
    setDraftTitle(node.title);
    setDraftConfig(JSON.stringify(node.config, null, 2));
    setEditorError("");
  }, [graphPosition, updateGraph]);

  const saveGraphNode = useCallback(() => {
    if (!selectedGraphNodeId) return;
    const title = draftTitle.trim();
    if (!title) {
      setEditorError("节点名称不能为空");
      return;
    }
    let config: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(draftConfig || "{}");
      if (!isRecord(parsed)) throw new Error("配置必须是 JSON 对象");
      config = parsed;
    } catch (error) {
      setEditorError(error instanceof Error ? error.message : "配置 JSON 无效");
      return;
    }
    updateGraph((current) => ({
      ...current,
      nodes: current.nodes.map((node) => node.id === selectedGraphNodeId
        ? { ...node, title, config }
        : node),
    }));
    setEditorError("");
  }, [draftConfig, draftTitle, selectedGraphNodeId, updateGraph]);

  const deleteGraphNode = useCallback((nodeId: string) => {
    const flowId = "graph:" + nodeId;
    const positions = { ...saved.current.positions };
    delete positions[flowId];
    saved.current.positions = positions;
    updateGraph((current) => ({
      ...current,
      nodes: current.nodes.filter((node) => node.id !== nodeId),
      connections: current.connections.filter((connection) =>
        connection.source_node_id !== nodeId && connection.target_node_id !== nodeId),
      runs: current.runs.filter((run) => run.node_id !== nodeId),
    }));
    setSelectedGraphNodeId((current) => current === nodeId ? null : current);
  }, [updateGraph]);

  const copyGraphNode = useCallback((nodeId: string) => {
    const source = productionGraph.nodes.find((node) => node.id === nodeId);
    if (!source) return;
    const copy: ProductionNode = {
      ...source,
      id: createId("node"),
      title: `${source.title} 副本`,
      config: JSON.parse(JSON.stringify(source.config || {})) as Record<string, unknown>,
      inputs: clonePorts(source.inputs),
      outputs: clonePorts(source.outputs),
    };
    const sourcePosition = nodes.find((node) => node.id === "graph:" + nodeId)?.position || graphPosition();
    saved.current.positions = {
      ...saved.current.positions,
      ["graph:" + copy.id]: { x: sourcePosition.x + 45, y: sourcePosition.y + 45 },
    };
    updateGraph((current) => ({ ...current, nodes: [...current.nodes, copy] }));
    setSelectedGraphNodeId(copy.id);
    setDraftTitle(copy.title);
    setDraftConfig(JSON.stringify(copy.config, null, 2));
    setEditorError("");
  }, [graphPosition, nodes, productionGraph.nodes, updateGraph]);

  const latestRunByNode = useMemo(() => {
    const latest = new Map<string, ProductionRun>();
    productionGraph.runs.forEach((run) => {
      const previous = latest.get(run.node_id);
      if (!previous || (run.updated_at || run.created_at) >= (previous.updated_at || previous.created_at)) {
        latest.set(run.node_id, run);
      }
    });
    return latest;
  }, [productionGraph.runs]);

  const historyNode = useMemo(
    () => productionGraph.nodes.find((node) => node.id === historyNodeId) || null,
    [historyNodeId, productionGraph.nodes],
  );
  const historyRuns = useMemo(() => productionGraph.runs
    .filter((run) => run.node_id === historyNodeId)
    .slice()
    .sort((a, b) => (b.updated_at || b.created_at).localeCompare(a.updated_at || a.created_at)),
  [historyNodeId, productionGraph.runs]);
  const selectedHistoryRun = historyRuns.find((run) => run.id === selectedHistoryRunId) || historyRuns[0] || null;
  const historyOutputKind = outputKindForNode(historyNode);

  const selectedGeneratorGroup = useMemo<GeneratorGroupConfig | null>(() => (
    selectedGraphNodeId
      ? parseGeneratorGroup(productionGraph.nodes.find((node) => node.id === selectedGraphNodeId)?.config.generator_group)
      : null
  ), [productionGraph.nodes, selectedGraphNodeId]);

  const openGeneratorGroupPicker = useCallback((kind: GeneratorGroupKind) => {
    setGeneratorGroupKind(kind);
    setGeneratorGroupShotIds(shots.filter((shot) => !shot.hidden).map((shot) => shot.id));
    setGraphActionError("");
    setShowGeneratorGroupPicker(true);
  }, [shots]);

  const createGeneratorGroupNode = useCallback(() => {
    const selectedShots = shots.filter((shot) => generatorGroupShotIds.includes(shot.id));
    if (!selectedShots.length) {
      setGraphActionError("至少选择一个镜头才能创建生成器组");
      return;
    }
    const node = createGraphNode(generatorGroupKind);
    const group = buildGeneratorGroup(generatorGroupKind, selectedShots);
    node.title = `${GRAPH_NODE_DEFINITIONS[generatorGroupKind].label}组 · ${group.items.length} 镜头`;
    node.config = { generator_group: group };
    const flowId = "graph:" + node.id;
    saved.current.positions = { ...saved.current.positions, [flowId]: graphPosition() };
    updateGraph((current) => ({ ...current, nodes: [...current.nodes, node] }));
    setSelectedGraphNodeId(node.id);
    setDraftTitle(node.title);
    setDraftConfig(JSON.stringify(node.config, null, 2));
    setEditorError("");
    setGraphActionError("");
    setShowGeneratorGroupPicker(false);
  }, [generatorGroupKind, generatorGroupShotIds, graphPosition, shots, updateGraph]);

  const saveGeneratorGroup = useCallback((group: GeneratorGroupConfig) => {
    if (!selectedGraphNodeId) return;
    updateGraph((current) => ({
      ...current,
      nodes: current.nodes.map((node) => node.id === selectedGraphNodeId
        ? { ...node, config: { ...node.config, generator_group: group } }
        : node),
    }));
    setDraftConfig((current) => {
      try {
        const parsed: unknown = JSON.parse(current || "{}");
        const base = isRecord(parsed) ? parsed : {};
        return JSON.stringify({ ...base, generator_group: group }, null, 2);
      } catch {
        return JSON.stringify({ generator_group: group }, null, 2);
      }
    });
    setEditorError("");
  }, [selectedGraphNodeId, updateGraph]);

  const updateNote = useCallback((noteId: string, text: string) => {
    setNodes((current) => current.map((node) =>
      node.data.kind === "note" && node.data.noteId === noteId
        ? { ...node, data: { ...node.data, text } }
        : node
    ));
  }, [setNodes]);

  const deleteNote = useCallback((noteId: string) => {
    const id = "note:" + noteId;
    setNodes((current) => current.filter((node) => node.id !== id));
    setManualEdges((current) => current.filter((edge) => edge.source !== id && edge.target !== id));
  }, [setNodes]);

  useEffect(() => {
    let active = true;
    setLoaded(false);
    setLoadError("");
    setSaveStatus("idle");
    saveRevision.current += 1;
    saved.current = EMPTY;
    setProductionGraph(EMPTY.graph);
    setSelectedGraphNodeId(null);
    setHistoryNodeId(null);
    setEditorError("");
    setGraphActionError("");
    setNodes([]);
    setManualEdges([]);
    setGroups([]);
    setViewportState(EMPTY.viewport);
    fetchCanvasState(projectId).then(async (state) => {
      if (!active) return;
      let graph = state.graph || EMPTY.graph;
      try {
        const history = await fetchProductionNodeRuns(projectId);
        graph = { ...graph, runs: history.runs };
      } catch (error) {
        console.warn("Could not refresh production node history on load:", error);
      }
      if (!active) return;
      saved.current = { ...EMPTY, ...state, graph };
      setProductionGraph(saved.current.graph || EMPTY.graph);
      setManualEdges(saved.current.edges || []);
      setGroups(saved.current.groups || []);
      setViewportState(saved.current.viewport || EMPTY.viewport);
      setViewport(saved.current.viewport || EMPTY.viewport);
    }).catch((error) => {
      if (!active) return;
      saved.current = EMPTY;
      setProductionGraph(EMPTY.graph);
      setSelectedGraphNodeId(null);
      setHistoryNodeId(null);
      setGraphActionError("");
      setManualEdges([]);
      setGroups([]);
      setViewportState(EMPTY.viewport);
      setViewport(EMPTY.viewport);
      setLoadError(error instanceof Error ? error.message : "布局读取失败");
    }).finally(() => { if (active) setLoaded(true); });
    return () => { active = false; };
  }, [projectId, loadAttempt, setNodes, setViewport]);

  useEffect(() => {
    if (!loaded) return;
    setNodes((current) => {
      const previous = new Map<string, CanvasNode>();
      current.forEach((node) => previous.set(node.id, node));
      const positions = saved.current.positions || {};
      const result: CanvasNode[] = [];
      const position = (id: string, fallback: { x: number; y: number }) =>
        previous.get(id)?.position || positions[id] || fallback;
      const open = (kind: "asset" | "scene" | "shot", id: string, sceneId?: string | null) =>
        () => onOpenNode(kind, id, sceneId);

      assets.forEach((asset, index) => {
        const id = "asset:" + asset.id;
        const type = asset.type === "character" ? "角色" : asset.type === "location" ? "地点" : asset.type === "prop" ? "道具" : asset.type;
        result.push({ id, type: "production", position: position(id, { x: 60, y: 70 + index * 205 }),
          data: { kind: "asset", source: "project", title: asset.name, subtitle: type, description: asset.description, onOpen: open("asset", asset.id) } });
      });

      let rowY = 70;
      const placed = new Set<string>();
      [...scenes].sort((a, b) => a.sequence_order - b.sequence_order).forEach((scene) => {
        const sceneShots = shots.filter((shot) => shot.scene_id === scene.id && !shot.hidden)
          .sort((a, b) => a.sequence_order - b.sequence_order);
        const sceneNodeId = "scene:" + scene.id;
        const subtitle = ["第" + (scene.sequence_order + 1) + "场", scene.mood, scene.time_of_day].filter(Boolean).join(" · ");
        result.push({ id: sceneNodeId, type: "production", position: position(sceneNodeId, { x: 420, y: rowY }),
          data: { kind: "scene", source: "project", sceneId: scene.id, title: scene.name, subtitle, description: scene.description, onOpen: open("scene", scene.id) } });
        sceneShots.forEach((shot, index) => {
          const id = "shot:" + shot.id;
          placed.add(shot.id);
          result.push({ id, type: "production", position: position(id, { x: 800, y: rowY + index * 180 }),
            data: {
              kind: "shot", source: "project", sceneId: scene.id, title: shot.name,
              subtitle: "镜头 " + (shot.sequence_order + 1) + (shot.shot_type ? " · " + shot.shot_type : ""),
              description: shot.description, status: shot.status, onOpen: open("shot", shot.id, scene.id),
            } });
        });
        rowY += Math.max(230, sceneShots.length * 180 + 45);
      });
      shots.filter((shot) => !shot.hidden && !placed.has(shot.id))
        .sort((a, b) => a.sequence_order - b.sequence_order).forEach((shot, index) => {
          const id = "shot:" + shot.id;
          result.push({ id, type: "production", position: position(id, { x: 800, y: rowY + index * 180 }),
            data: {
              kind: "shot", source: "project", sceneId: null, title: shot.name, subtitle: "未分配场景 · 镜头 " + (shot.sequence_order + 1),
              description: shot.description, status: shot.status, onOpen: open("shot", shot.id, null),
            } });
        });

      productionGraph.nodes.forEach((graphNode, index) => {
        const id = "graph:" + graphNode.id;
        const definition = GRAPH_NODE_DEFINITIONS[graphNode.kind];
        result.push({
          id,
          type: "production",
          position: position(id, { x: 1240, y: 70 + index * 190 }),
          data: {
            kind: "graph",
            source: "manual",
            productionNodeId: graphNode.id,
            productionKind: graphNode.kind,
            graphInputs: graphNode.inputs,
            graphOutputs: graphNode.outputs,
            latestRun: latestRunByNode.get(graphNode.id),
            title: graphNode.title,
            subtitle: `${graphNode.inputs.length} 输入 · ${graphNode.outputs.length} 输出`,
            description: definition.description,
            onGraphOpen: () => openGraphEditor(graphNode.id),
            onRun: (scope) => { void runGraphNode(graphNode.id, scope); },
            onRunAction: (action) => {
              const run = latestRunByNode.get(graphNode.id);
              if (run) void controlGraphRun(run.id, action);
            },
            onHistoryOpen: () => { setHistoryNodeId(graphNode.id); setSelectedHistoryRunId(null); },
          },
        });
      });

      const currentNotes = current.filter((node) => node.data.kind === "note");
      const noteIds = new Set(currentNotes.map((node) => node.data.noteId));
      const notes: CanvasNode[] = currentNotes.map((node) => ({
        ...node, data: { ...node.data, source: "manual", onNoteChange: updateNote, onDeleteNote: deleteNote },
      }));
      (saved.current.notes || []).forEach((note, index) => {
        if (noteIds.has(note.id)) return;
        const id = "note:" + note.id;
        notes.push({ id, type: "production", position: positions[id] || { x: 1200, y: 70 + index * 190 },
          data: { kind: "note", source: "manual", title: "便笺", noteId: note.id, text: note.text, onNoteChange: updateNote, onDeleteNote: deleteNote } });
      });
      return [...result, ...notes];
    });
  }, [loaded, assets, scenes, shots, productionGraph.nodes, latestRunByNode, onOpenNode, openGraphEditor, runGraphNode, controlGraphRun, updateNote, deleteNote, setHistoryNodeId, setNodes]);

  const autoEdges = useMemo<Edge[]>(() => {
    const ids = new Set(nodes.map((node) => node.id));
    const result: Edge[] = [];
    scenes.forEach((scene) => (scene.reference_assets || []).forEach((ref) => {
      const source = "asset:" + ref.asset_id;
      const target = "scene:" + scene.id;
      if (ids.has(source) && ids.has(target)) result.push({
        id: "reference:" + ref.asset_id + ":" + scene.id, source, target, type: "smoothstep",
        label: "参考素材", markerEnd: { type: MarkerType.ArrowClosed }, style: { stroke: "#718096", strokeWidth: 1.5 },
      });
    }));
    shots.forEach((shot) => {
      const source = shot.scene_id ? "scene:" + shot.scene_id : "";
      const target = "shot:" + shot.id;
      if (source && ids.has(source) && ids.has(target)) result.push({
        id: "shot-link:" + shot.scene_id + ":" + shot.id, source, target, type: "smoothstep",
        label: "分镜", markerEnd: { type: MarkerType.ArrowClosed }, style: { stroke: "#718096", strokeWidth: 1.5 },
      });
    });
    return result;
  }, [scenes, shots, nodes]);

  const graphEdges = useMemo<Edge[]>(() => {
    const ids = new Set(productionGraph.nodes.map((node) => "graph:" + node.id));
    return productionGraph.connections
      .filter((connection) => ids.has("graph:" + connection.source_node_id) && ids.has("graph:" + connection.target_node_id))
      .map((connection) => ({
        id: "graph:" + connection.id,
        source: "graph:" + connection.source_node_id,
        target: "graph:" + connection.target_node_id,
        sourceHandle: connection.source_port_id,
        targetHandle: connection.target_port_id,
        type: "smoothstep" as const,
        markerEnd: { type: MarkerType.ArrowClosed },
        style: { stroke: "#22d3ee", strokeWidth: 2 },
      }));
  }, [productionGraph.connections, productionGraph.nodes]);

  const validIds = useMemo(() => new Set(nodes.map((node) => node.id)), [nodes]);
  const visibleManual = useMemo(() => manualEdges.filter((edge) => validIds.has(edge.source) && validIds.has(edge.target)), [manualEdges, validIds]);
  const edges = useMemo<Edge[]>(() => [...autoEdges, ...graphEdges, ...visibleManual.map((edge) => ({
    id: "manual:" + edge.id, source: edge.source, target: edge.target, type: "smoothstep" as const,
    markerEnd: { type: MarkerType.ArrowClosed },
    style: { stroke: "#c084fc", strokeWidth: 1.8, strokeDasharray: "6 4" },
  }))], [autoEdges, graphEdges, visibleManual]);

  const connect = useCallback((connection: Connection) => {
    if (!connection.source || !connection.target || connection.source === connection.target) return;
    const sourceIsGraph = connection.source.startsWith("graph:");
    const targetIsGraph = connection.target.startsWith("graph:");
    if (sourceIsGraph || targetIsGraph) {
      if (!sourceIsGraph || !targetIsGraph || !connection.sourceHandle || !connection.targetHandle) {
        setGraphActionError("工作节点连接必须使用两个类型化端口");
        return;
      }
      const sourceNodeId = connection.source.slice("graph:".length);
      const targetNodeId = connection.target.slice("graph:".length);
      const sourceNode = productionGraph.nodes.find((node) => node.id === sourceNodeId);
      const targetNode = productionGraph.nodes.find((node) => node.id === targetNodeId);
      const sourcePort = sourceNode?.outputs.find((port) => port.id === connection.sourceHandle);
      const targetPort = targetNode?.inputs.find((port) => port.id === connection.targetHandle);
      if (!sourceNode || !targetNode || !sourcePort || !targetPort) {
        setGraphActionError("连接引用了不存在的节点或端口");
        return;
      }
      if (!arePortTypesCompatible(sourcePort.type, targetPort.type)) {
        setGraphActionError(`端口类型不兼容：${sourcePort.type} → ${targetPort.type}`);
        return;
      }
      if (productionGraph.connections.some((item) => item.source_node_id === sourceNodeId
        && item.source_port_id === sourcePort.id && item.target_node_id === targetNodeId
        && item.target_port_id === targetPort.id)) {
        return;
      }
      if (!targetPort.multiple && productionGraph.connections.some((item) => item.target_node_id === targetNodeId
        && item.target_port_id === targetPort.id)) {
        setGraphActionError("目标输入端口不允许多个连接");
        return;
      }
      updateGraph((current) => ({
        ...current,
        connections: [...current.connections, {
          id: createId("connection"),
          source_node_id: sourceNodeId,
          source_port_id: sourcePort.id,
          target_node_id: targetNodeId,
          target_port_id: targetPort.id,
        }],
      }));
      setGraphActionError("");
      return;
    }
    if ([...autoEdges, ...visibleManual].some((edge) => edge.source === connection.source && edge.target === connection.target)) return;
    const id = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36);
    setManualEdges((current) => [...current, { id, source: connection.source!, target: connection.target! }]);
  }, [autoEdges, productionGraph.connections, productionGraph.nodes, updateGraph, visibleManual]);

  const edgesChanged = useCallback<OnEdgesChange<Edge>>((changes) => {
    const removed = new Set(changes.getByType("remove").map((change) => change.id));
    const graphRemoved = new Set([...removed].filter((id) => id.startsWith("graph:")).map((id) => id.slice("graph:".length)));
    const manualRemoved = new Set([...removed].filter((id) => id.startsWith("manual:")).map((id) => id.slice("manual:".length)));
    if (graphRemoved.size) updateGraph((current) => ({
      ...current,
      connections: current.connections.filter((connection) => !graphRemoved.has(connection.id)),
    }));
    if (manualRemoved.size) setManualEdges((current) => current.filter((edge) => !manualRemoved.has(edge.id)));
  }, [updateGraph]);

  const moveEnded = useCallback((_event: unknown, next: CanvasViewport) => setViewportState(next), []);

  const selectedNodeIds = useMemo(() => nodes.filter((node) => node.selected).map((node) => node.id), [nodes]);

  const autoLayout = useCallback(() => {
    const columns: Record<NodeData["kind"], number> = { asset: 0, scene: 1, shot: 2, graph: 3, note: 4 };
    const counters: Record<NodeData["kind"], number> = { asset: 0, scene: 0, shot: 0, graph: 0, note: 0 };
    setNodes((current) => current.map((node) => {
      const kind = node.data.kind;
      const row = counters[kind]++;
      return { ...node, position: { x: 80 + columns[kind] * 360, y: 70 + row * 190 } };
    }));
    setGraphActionError("");
  }, [setNodes]);

  const createCanvasGroup = useCallback(() => {
    if (selectedNodeIds.length < 2) {
      setGraphActionError("至少框选两个节点才能分组");
      return;
    }
    const group: CanvasGroup = {
      id: createId("group"),
      title: `分组 ${groups.length + 1}`,
      node_ids: selectedNodeIds,
      collapsed: false,
    };
    setGroups((current) => [...current, group]);
    setGraphActionError("");
  }, [groups.length, selectedNodeIds]);

  const toggleCanvasGroup = useCallback((groupId: string) => {
    setGroups((current) => current.map((group) => group.id === groupId
      ? { ...group, collapsed: !group.collapsed }
      : group));
  }, []);

  const deleteCanvasGroup = useCallback((groupId: string) => {
    setGroups((current) => current.filter((group) => group.id !== groupId));
  }, []);

  const focusCanvasGroup = useCallback((group: CanvasGroup) => {
    const ids = new Set(group.node_ids);
    setNodes((current) => current.map((node) => ({ ...node, selected: ids.has(node.id) })));
    void fitView({ nodes: group.node_ids.map((id) => ({ id })), padding: 0.2, duration: 300 });
  }, [fitView, setNodes]);

  const collapsedNodeIds = useMemo(() => new Set(
    groups.filter((group) => group.collapsed).flatMap((group) => group.node_ids),
  ), [groups]);

  const visibleNodes = useMemo(() => nodes.filter((node) => {
    const data = node.data;
    if (collapsedNodeIds.has(node.id)) return false;
    if (filterKind !== "all" && data.kind !== filterKind) return false;
    if (filterSource !== "all" && data.source !== filterSource) return false;
    if (filterSceneId && data.sceneId !== filterSceneId) return false;
    if (filterStatus !== "all") {
      const runStatus = data.latestRun?.status;
      const status = runStatus || (data.kind === "shot" ? data.status : undefined);
      if (filterStatus === "none" && status) return false;
      if (filterStatus === "active" && !["queued", "running", "paused"].includes(status || "")) return false;
      if (filterStatus === "failed" && status !== "failed") return false;
      if (filterStatus === "succeeded" && !["succeeded", "skipped", "complete", "frame_generated", "video_generated"].includes(status || "")) return false;
    }
    return true;
  }), [collapsedNodeIds, filterKind, filterSceneId, filterSource, filterStatus, nodes]);

  const visibleNodeIds = useMemo(() => new Set(visibleNodes.map((node) => node.id)), [visibleNodes]);
  const visibleEdges = useMemo(
    () => edges.filter((edge) => visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target)),
    [edges, visibleNodeIds],
  );

  const addNote = useCallback(() => {
    const id = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36);
    const bounds = document.querySelector(".production-canvas-flow")?.getBoundingClientRect();
    const position = {
      x: ((bounds?.width || 1000) / 2 - viewport.x) / viewport.zoom,
      y: ((bounds?.height || 700) / 2 - viewport.y) / viewport.zoom,
    };
    setNodes((current) => [...current, {
      id: "note:" + id, type: "production", position,
      data: { kind: "note", source: "manual", title: "便笺", noteId: id, text: "", onNoteChange: updateNote, onDeleteNote: deleteNote },
    }]);
  }, [deleteNote, updateNote, setNodes, viewport]);

  const exportGraph = useCallback(() => {
    const positions: Record<string, CanvasPosition> = {};
    productionGraph.nodes.forEach((node) => {
      const flowNode = nodes.find((item) => item.id === "graph:" + node.id);
      if (flowNode) positions[node.id] = flowNode.position;
    });
    const payload = {
      format: "ai-movie-studio-production-graph",
      schema_version: productionGraph.schema_version,
      project_id: projectId,
      graph: productionGraph,
      positions,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${projectId}-production-nodes.json`;
    link.click();
    URL.revokeObjectURL(url);
  }, [nodes, productionGraph, projectId]);

  const importGraph = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const payload: unknown = JSON.parse(await file.text());
      const rawGraph = isRecord(payload) && isRecord(payload.graph) ? payload.graph : payload;
      if (!isRecord(rawGraph) || !Array.isArray(rawGraph.nodes)) {
        throw new Error("文件中没有可导入的工作节点");
      }
      const imported = rawGraph.nodes.map(graphNodeFromImport).filter(
        (item): item is { node: ProductionNode; originalId: string } => item !== null,
      );
      if (!imported.length) throw new Error("文件中没有有效的工作节点");
      const idMap = new Map(imported.map((item) => [item.originalId, item.node.id]));
      const connections = Array.isArray(rawGraph.connections)
        ? rawGraph.connections.flatMap((value) => {
          if (!isRecord(value) || typeof value.source_node_id !== "string" || typeof value.target_node_id !== "string"
            || typeof value.source_port_id !== "string" || typeof value.target_port_id !== "string") return [];
          const sourceNodeId = idMap.get(value.source_node_id);
          const targetNodeId = idMap.get(value.target_node_id);
          if (!sourceNodeId || !targetNodeId) return [];
          return [{
            id: createId("connection"),
            source_node_id: sourceNodeId,
            source_port_id: value.source_port_id,
            target_node_id: targetNodeId,
            target_port_id: value.target_port_id,
          }];
        })
        : [];
      const rawPositions = isRecord(payload) && isRecord(payload.positions) ? payload.positions : {};
      const fallback = graphPosition();
      const importedPositions: Record<string, CanvasPosition> = {};
      imported.forEach(({ node, originalId }, index) => {
        const position = rawPositions[originalId];
        importedPositions["graph:" + node.id] = isRecord(position)
          && typeof position.x === "number" && typeof position.y === "number"
          ? { x: position.x, y: position.y }
          : { x: fallback.x + (index % 3) * 300, y: fallback.y + Math.floor(index / 3) * 190 };
      });
      saved.current.positions = { ...saved.current.positions, ...importedPositions };
      updateGraph((current) => ({
        ...current,
        nodes: [...current.nodes, ...imported.map((item) => item.node)],
        connections: [...current.connections, ...connections],
      }));
      const first = imported[0].node;
      setSelectedGraphNodeId(first.id);
      setDraftTitle(first.title);
      setDraftConfig(JSON.stringify(first.config, null, 2));
      setEditorError("");
      setGraphActionError("");
    } catch (error) {
      setGraphActionError(error instanceof Error ? error.message : "导入工作节点失败");
    }
  }, [graphPosition, updateGraph]);

  const selectedGraphNode = useMemo(
    () => productionGraph.nodes.find((node) => node.id === selectedGraphNodeId) || null,
    [productionGraph.nodes, selectedGraphNodeId],
  );

  const downstreamOptions = useMemo(() => {
    if (!selectedGraphNode) return [];
    return GRAPH_NODE_KINDS.filter((kind) => GRAPH_NODE_DEFINITIONS[kind].inputs.some((targetPort) =>
      selectedGraphNode.outputs.some((sourcePort) => arePortTypesCompatible(sourcePort.type, targetPort.type))));
  }, [selectedGraphNode]);

  useEffect(() => {
    if (downstreamOptions.length && !downstreamOptions.includes(downstreamKind)) {
      setDownstreamKind(downstreamOptions[0]);
    }
  }, [downstreamKind, downstreamOptions]);

  const createDownstreamNode = useCallback(() => {
    if (!selectedGraphNode || !downstreamOptions.includes(downstreamKind)) return;
    const definition = GRAPH_NODE_DEFINITIONS[downstreamKind];
    const sourcePort = selectedGraphNode.outputs.find((port) =>
      definition.inputs.some((targetPort) => arePortTypesCompatible(port.type, targetPort.type)));
    const targetPort = sourcePort
      ? definition.inputs.find((port) => arePortTypesCompatible(sourcePort.type, port.type))
      : null;
    if (!sourcePort || !targetPort) {
      setGraphActionError("当前节点没有可用的兼容下游端口");
      return;
    }
    const node = createGraphNode(downstreamKind);
    node.title = `${selectedGraphNode.title} → ${definition.label}`;
    node.config = {
      upstream: { node_id: selectedGraphNode.id, port_id: sourcePort.id },
    };
    const sourcePosition = nodes.find((item) => item.id === `graph:${selectedGraphNode.id}`)?.position || graphPosition();
    const flowId = `graph:${node.id}`;
    saved.current.positions = {
      ...saved.current.positions,
      [flowId]: { x: sourcePosition.x + 360, y: sourcePosition.y },
    };
    updateGraph((current) => ({
      ...current,
      nodes: [...current.nodes, node],
      connections: [...current.connections, {
        id: createId("connection"),
        source_node_id: selectedGraphNode.id,
        source_port_id: sourcePort.id,
        target_node_id: node.id,
        target_port_id: targetPort.id,
      }],
    }));
    setSelectedGraphNodeId(node.id);
    setDraftTitle(node.title);
    setDraftConfig(JSON.stringify(node.config, null, 2));
    setEditorError("");
    setGraphActionError(`已创建并连接下游节点：${definition.label}`);
  }, [downstreamKind, downstreamOptions, graphPosition, nodes, selectedGraphNode, updateGraph]);

  const beginHandoff = useCallback((referenceId: string, mode: "shot" | "timeline") => {
    setHandoff({ referenceId, mode });
    setHandoffShotId(shots.find((shot) => !shot.hidden)?.id || "");
    setHandoffMessage("");
    setGraphActionError("");
  }, [shots]);

  const applyHandoff = useCallback(async () => {
    if (!handoff || !selectedHistoryRun || !historyNode) return;
    const reference = productionGraph.media_references.find((item) => item.id === handoff.referenceId);
    const sourceUrl = reference?.url || reference?.id;
    if (!sourceUrl) {
      setHandoffMessage("该输出没有可回写的引用地址");
      return;
    }
    try {
      setHandoffBusy(true);
      setHandoffMessage("");
      const outputKind = outputKindForNode(historyNode);
      if (handoff.mode === "shot") {
        const shot = shots.find((item) => item.id === handoffShotId);
        if (!shot) throw new Error("请选择要接收分镜结果的镜头");
        if (outputKind !== "image") throw new Error("只有图片节点输出可以送入分镜帧");
        await updateShot(projectId, shot.id, {
          frame_image_path: sourceUrl,
          generation_recipe: {
            ...(isRecord(shot.generation_recipe) ? shot.generation_recipe : {}),
            canvas_handoff: {
              run_id: selectedHistoryRun.id,
              node_id: historyNode.id,
              reference_id: handoff.referenceId,
              version_id: reference?.version_id || null,
              approved_at: new Date().toISOString(),
            },
          },
        });
        setHandoffMessage(`已将输出送入镜头“${shot.name}”的分镜帧`);
      } else {
        if (!outputKind || !["image", "video", "audio"].includes(outputKind)) {
          throw new Error("当前节点没有可送入时间线的媒体输出");
        }
        const timeline = await getTimeline(projectId);
        if (timeline.projectId && timeline.projectId !== projectId) throw new Error("时间线项目不匹配，已停止写入");
        const duration = typeof reference?.snapshot?.duration_seconds === "number"
          && reference.snapshot.duration_seconds > 0 ? reference.snapshot.duration_seconds : 5;
        const sourceType = outputKind === "image" ? "asset_image" : outputKind;
        const nextTimeline = appendCanvasOutputToTimeline(
          timeline,
          sourceType,
          `canvas:${projectId}:${handoff.referenceId}`,
          `${historyNode.title} · 画布审核输出`,
          sourceUrl,
          duration,
        );
        await saveTimeline(projectId, nextTimeline);
        useStudioStore.getState().hydrateTimeline(nextTimeline);
        setHandoffMessage(`已将输出追加到时间线${outputKind === "audio" ? "音频轨" : "视频轨"}；来源引用已写入片段`);
      }
      setGraphActionError("");
    } catch (error) {
      setHandoffMessage(error instanceof Error ? error.message : "审核结果回写失败");
    } finally {
      setHandoffBusy(false);
    }
  }, [handoff, handoffShotId, historyNode, productionGraph.media_references, projectId, selectedHistoryRun, shots]);

  useEffect(() => {
    if (!loaded || loadError) return;
    onDirtyChange?.(true);
    const timer = setTimeout(async () => {
      const state: ProjectCanvasState = {
        graph: productionGraph,
        positions: Object.fromEntries(nodes.map((node) => [node.id, node.position])),
        notes: nodes.filter((node) => node.data.kind === "note" && !!node.data.noteId)
          .map((node) => ({ id: node.data.noteId!, text: node.data.text || "" })),
        edges: manualEdges, groups, viewport,
      };
      const revision = ++saveRevision.current;
      setSaveStatus("saving");
      const operation = saveQueue.current.catch(() => undefined).then(async () => {
        await saveCanvasState(projectId, state);
      });
      saveQueue.current = operation;
      try {
        await operation;
        if (revision === saveRevision.current) {
          setSaveStatus("saved");
          onDirtyChange?.(false);
        }
      } catch (error) {
        console.error("Failed to save canvas:", error);
        if (revision === saveRevision.current) {
          setSaveStatus("error");
          onDirtyChange?.(true);
        }
      }
    }, 650);
    return () => clearTimeout(timer);
  }, [groups, loadError, loaded, manualEdges, nodes, onDirtyChange, productionGraph, projectId, viewport]);

  const status = saveStatus === "saving" ? "保存中…" : saveStatus === "saved" ? "已保存" :
    saveStatus === "error" ? "保存失败" : loaded ? "自动保存" : "读取中…";

  return (
    <div className="flex h-full min-h-0 flex-col bg-studio-bg">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-studio-border bg-studio-panel/50 px-3">
        <span className="text-xs font-semibold text-studio-text">项目画布</span>
        <span className="text-[10px] text-studio-muted">{assets.length} 素材 · {scenes.length} 场景 · {shots.filter((shot) => !shot.hidden).length} 镜头 · {productionGraph.nodes.length} 工作节点</span>
        <button type="button" onClick={addNote} className="ml-2 flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent">
          <StickyNote className="h-3 w-3" />添加便笺
        </button>
        <select aria-label="工作节点类型" value={newGraphKind} onChange={(event) => setNewGraphKind(event.target.value as ProductionNodeKind)}
          className="ml-1 h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none focus:border-studio-accent">
          {GRAPH_NODE_KINDS.map((kind) => <option key={kind} value={kind}>{GRAPH_NODE_DEFINITIONS[kind].label}</option>)}
        </select>
        <button type="button" onClick={() => { addGraphNode(newGraphKind); setGraphActionError(""); }}
          className="flex items-center gap-1 rounded-md border border-cyan-400/30 px-2 py-1 text-[10px] text-cyan-200 hover:border-cyan-300/60 hover:text-cyan-100">
          <Plus className="h-3 w-3" />添加节点
        </button>
        <select aria-label="生成器组类型" value={generatorGroupKind} onChange={(event) => setGeneratorGroupKind(event.target.value as GeneratorGroupKind)}
          className="ml-1 h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none focus:border-studio-accent">
          <option value="image">图片组</option>
          <option value="video">视频组</option>
        </select>
        <button type="button" onClick={() => openGeneratorGroupPicker(generatorGroupKind)}
          className="flex items-center gap-1 rounded-md border border-emerald-400/30 px-2 py-1 text-[10px] text-emerald-200 hover:border-emerald-300/60 hover:text-emerald-100">
          <Plus className="h-3 w-3" />从镜头建组
        </button>
        <button type="button" onClick={exportGraph} disabled={!productionGraph.nodes.length}
          className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent disabled:cursor-not-allowed disabled:opacity-40">
          <Download className="h-3 w-3" />导出
        </button>
        <button type="button" onClick={() => importInput.current?.click()}
          className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent">
          <Upload className="h-3 w-3" />导入
        </button>
        <DirectorTemplateControls projectId={projectId} hasNodes={productionGraph.nodes.length > 0} />
        <input ref={importInput} type="file" accept="application/json,.json" className="hidden" onChange={importGraph} />
        {graphActionError && <span className="max-w-52 truncate text-[10px] text-studio-danger" title={graphActionError}>{graphActionError}</span>}
        {loadError ? (
          <span className="ml-auto flex items-center gap-2 text-[10px] text-studio-danger">
            读取失败：{loadError}
            <button type="button" onClick={() => setLoadAttempt((attempt) => attempt + 1)} className="underline hover:text-studio-text">重试</button>
          </span>
        ) : <span className="ml-auto text-[10px] text-studio-muted">{status}</span>}
      </div>
      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-1.5 border-b border-studio-border bg-studio-panel/30 px-3 py-1">
        <span className="mr-1 text-[10px] text-studio-muted">筛选</span>
        <select aria-label="场景筛选" value={filterSceneId} onChange={(event) => setFilterSceneId(event.target.value)}
          className="h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none">
          <option value="">全部场景</option>
          {scenes.slice().sort((a, b) => a.sequence_order - b.sequence_order).map((scene) => <option key={scene.id} value={scene.id}>{scene.name}</option>)}
        </select>
        <select aria-label="节点类型筛选" value={filterKind} onChange={(event) => setFilterKind(event.target.value as typeof filterKind)}
          className="h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none">
          <option value="all">全部类型</option>
          <option value="asset">素材</option><option value="scene">场景</option><option value="shot">镜头</option>
          <option value="graph">工作节点</option><option value="note">便笺</option>
        </select>
        <select aria-label="状态筛选" value={filterStatus} onChange={(event) => setFilterStatus(event.target.value as typeof filterStatus)}
          className="h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none">
          <option value="all">全部状态</option><option value="active">运行中</option><option value="failed">失败</option><option value="succeeded">完成</option><option value="none">未运行</option>
        </select>
        <select aria-label="来源筛选" value={filterSource} onChange={(event) => setFilterSource(event.target.value as typeof filterSource)}
          className="h-7 rounded-md border border-studio-border bg-studio-panel px-2 text-[10px] text-studio-text outline-none">
          <option value="all">全部来源</option><option value="project">项目数据</option><option value="manual">画布创建</option>
        </select>
        <button type="button" onClick={autoLayout}
          className="rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent">自动布局</button>
        <button type="button" onClick={createCanvasGroup} disabled={selectedNodeIds.length < 2}
          className="rounded-md border border-amber-400/30 px-2 py-1 text-[10px] text-amber-200 hover:border-amber-300/60 disabled:cursor-not-allowed disabled:opacity-40">分组所选（{selectedNodeIds.length}）</button>
        <span className="ml-auto text-[10px] text-studio-muted">显示 {visibleNodes.length}/{nodes.length} · {groups.length} 个分组</span>
      </div>
      <div className="relative min-h-0 flex-1">
        {groups.length > 0 && (
          <div className="absolute left-3 top-3 z-10 w-64 rounded-lg border border-amber-400/30 bg-studio-panel/95 p-2 shadow-xl backdrop-blur">
            <div className="mb-1 flex items-center justify-between px-1">
              <span className="text-[10px] font-semibold text-amber-100">画布分组</span>
              <span className="text-[10px] text-studio-muted">{groups.length}</span>
            </div>
            <div className="space-y-1">
              {groups.map((group) => (
                <div key={group.id} className="flex items-center gap-1 rounded-md border border-studio-border/70 px-1.5 py-1">
                  <button type="button" className="nodrag nopan min-w-0 flex-1 truncate text-left text-[10px] text-studio-text hover:text-amber-100"
                    title="定位到分组" onClick={() => focusCanvasGroup(group)}>
                    {group.title} <span className="text-studio-muted">({group.node_ids.length})</span>
                  </button>
                  <button type="button" className="nodrag nopan rounded px-1 text-[10px] text-studio-muted hover:bg-white/10 hover:text-studio-text"
                    onClick={() => toggleCanvasGroup(group.id)}>{group.collapsed ? "展开" : "折叠"}</button>
                  <button type="button" className="nodrag nopan rounded px-1 text-[10px] text-studio-muted hover:bg-red-500/20 hover:text-red-200"
                    aria-label={`删除${group.title}`} onClick={() => deleteCanvasGroup(group.id)}>×</button>
                </div>
              ))}
            </div>
          </div>
        )}
        <ReactFlow
          className="production-canvas-flow" nodes={visibleNodes} edges={visibleEdges} nodeTypes={nodeTypes}
          onNodesChange={onNodesChange} onEdgesChange={edgesChanged} onConnect={connect} onMoveEnd={moveEnded}
          onNodeClick={(_event, node) => {
            const data = node.data as NodeData;
            if (data.kind === "graph" && data.productionNodeId) openGraphEditor(data.productionNodeId);
          }}
          selectionOnDrag selectionMode={SelectionMode.Partial} fitView={false} minZoom={0.1} maxZoom={2.5} deleteKeyCode={null} proOptions={{ hideAttribution: false }}
        >
          <Background color="#5b6472" gap={22} size={1} />
          <Controls position="bottom-left" />
          <MiniMap position="bottom-right" pannable zoomable
            nodeColor={(node) => {
              const kind = (node.data as NodeData).kind;
              return kind === "note" ? "#b7791f" : kind === "graph" ? "#0891b2" : kind === "shot" ? "#805ad5" : kind === "scene" ? "#3182ce" : "#38a169";
            }}
            maskColor="rgba(15, 18, 25, 0.72)" />
        </ReactFlow>
        {showGeneratorGroupPicker && (
          <div className="absolute inset-0 z-20 flex items-center justify-center bg-black/30 p-6">
            <div className="w-full max-w-xl rounded-xl border border-emerald-400/30 bg-studio-panel p-4 shadow-2xl">
              <div className="flex items-center gap-2">
                <div className="flex-1">
                  <p className="text-sm font-semibold text-studio-text">从镜头创建{generatorGroupKind === "image" ? "图片" : "视频"}生成器组</p>
                  <p className="mt-1 text-[10px] text-studio-muted">先选择镜头，创建后仍可在组内逐镜头修改参数和参考图。</p>
                </div>
                <button type="button" className="rounded p-1 text-studio-muted hover:bg-white/10 hover:text-studio-text"
                  onClick={() => setShowGeneratorGroupPicker(false)}><X className="h-4 w-4" /></button>
              </div>
              <div className="mt-3 flex items-center gap-2 text-[10px] text-studio-muted">
                <button type="button" className="underline hover:text-studio-text"
                  onClick={() => setGeneratorGroupShotIds(shots.filter((shot) => !shot.hidden).map((shot) => shot.id))}>全选</button>
                <button type="button" className="underline hover:text-studio-text"
                  onClick={() => setGeneratorGroupShotIds([])}>清空</button>
                <span className="ml-auto">已选 {generatorGroupShotIds.length} 个</span>
              </div>
              <div className="mt-2 max-h-72 space-y-1 overflow-y-auto rounded-md border border-studio-border p-2">
                {shots.filter((shot) => !shot.hidden).map((shot) => (
                  <label key={shot.id} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-white/5">
                    <input type="checkbox" checked={generatorGroupShotIds.includes(shot.id)}
                      onChange={(event) => setGeneratorGroupShotIds((current) => event.target.checked
                        ? [...current, shot.id]
                        : current.filter((id) => id !== shot.id))} />
                    <span className="flex-1 truncate text-studio-text">{shot.name}</span>
                    <span className="text-[10px] text-studio-muted">镜头 {shot.sequence_order + 1}</span>
                  </label>
                ))}
                {!shots.filter((shot) => !shot.hidden).length && <p className="p-4 text-center text-xs text-studio-muted">当前项目没有可用镜头。</p>}
              </div>
              <div className="mt-3 flex justify-end gap-2">
                <button type="button" className="rounded-md border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:text-studio-text"
                  onClick={() => setShowGeneratorGroupPicker(false)}>取消</button>
                <button type="button" disabled={!generatorGroupShotIds.length} className="rounded-md bg-emerald-500/20 px-3 py-1.5 text-xs text-emerald-100 hover:bg-emerald-500/30 disabled:cursor-not-allowed disabled:opacity-40"
                  onClick={createGeneratorGroupNode}>创建生成器组</button>
              </div>
            </div>
          </div>
        )}
        {selectedGraphNode && (
          <aside className="absolute right-3 top-3 z-10 w-[330px] rounded-xl border border-cyan-400/30 bg-studio-panel/95 p-4 shadow-2xl backdrop-blur">
            <div className="flex items-center gap-2">
              <div className="flex-1">
                <p className="text-[10px] font-semibold uppercase tracking-wider text-cyan-300">工作节点编辑器</p>
                <p className="mt-1 text-[10px] text-studio-muted">{GRAPH_NODE_DEFINITIONS[selectedGraphNode.kind].label} · {selectedGraphNode.id}</p>
              </div>
              <button type="button" className="rounded p-1 text-studio-muted hover:bg-white/10 hover:text-studio-text" title="关闭编辑器"
                onClick={() => setSelectedGraphNodeId(null)}><X className="h-4 w-4" /></button>
            </div>
            <label className="mt-4 block text-[10px] text-studio-muted">节点名称
              <input value={draftTitle} onChange={(event) => setDraftTitle(event.target.value)}
                className="mt-1 w-full rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-xs text-studio-text outline-none focus:border-cyan-400" />
            </label>
            <label className="mt-3 block text-[10px] text-studio-muted">节点配置 JSON
              <textarea value={draftConfig} onChange={(event) => setDraftConfig(event.target.value)} rows={8}
                className="mt-1 w-full resize-y rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 font-mono text-[10px] leading-4 text-studio-text outline-none focus:border-cyan-400" />
            </label>
            <div className="mt-3 rounded-md border border-cyan-400/20 bg-cyan-950/15 p-2">
              <p className="text-[10px] font-semibold text-cyan-100">从当前节点创建下游</p>
              {downstreamOptions.length ? (
                <>
                  <p className="mt-1 text-[9px] leading-4 text-studio-muted">按端口类型自动选择第一个兼容输入，并立即写入生产图连接。</p>
                  <div className="mt-2 flex gap-1.5">
                    <select value={downstreamKind} onChange={(event) => setDownstreamKind(event.target.value as ProductionNodeKind)}
                      className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-cyan-400">
                      {downstreamOptions.map((kind) => <option key={kind} value={kind}>{GRAPH_NODE_DEFINITIONS[kind].label}</option>)}
                    </select>
                    <button type="button" onClick={createDownstreamNode}
                      className="rounded bg-cyan-500/20 px-2 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/30">创建并连接</button>
                  </div>
                </>
              ) : <p className="mt-1 text-[9px] text-studio-muted">当前节点没有可兼容的下游输入端口。</p>}
            </div>
            {selectedGeneratorGroup && (
              <GeneratorGroupPanel
                key={selectedGraphNode.id}
                projectId={projectId}
                config={selectedGeneratorGroup}
                onSave={saveGeneratorGroup}
              />
            )}
            {editorError && <p className="mt-2 text-[10px] text-studio-danger">{editorError}</p>}
            <div className="mt-3 flex items-center gap-2">
              <button type="button" onClick={saveGraphNode}
                className="rounded-md bg-cyan-500/20 px-3 py-1.5 text-[10px] font-medium text-cyan-100 hover:bg-cyan-500/30">保存节点</button>
              <button type="button" onClick={() => { copyGraphNode(selectedGraphNode.id); setGraphActionError(""); }}
                className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent"><Copy className="h-3 w-3" />复制</button>
              <button type="button" onClick={() => deleteGraphNode(selectedGraphNode.id)}
                className="flex items-center gap-1 rounded-md border border-red-400/30 px-2 py-1.5 text-[10px] text-red-300 hover:border-red-300/60"><Trash2 className="h-3 w-3" />删除</button>
            </div>
          </aside>
        )}
        {historyNode && (
          <aside className={`absolute ${selectedGraphNode ? "right-[350px]" : "right-3"} top-3 z-10 flex max-h-[calc(100%-24px)] w-[360px] flex-col rounded-xl border border-cyan-400/30 bg-studio-panel/95 p-4 shadow-2xl backdrop-blur`}>
            <div className="flex items-center gap-2">
              <div className="flex-1">
                <p className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-cyan-300">
                  <History className="h-3 w-3" />执行历史
                </p>
                <p className="mt-1 truncate text-[10px] text-studio-muted">{historyNode.title} · {historyRuns.length} 次运行</p>
              </div>
              <button type="button" className="rounded p-1 text-studio-muted hover:bg-white/10 hover:text-studio-text" title="关闭执行历史"
                onClick={() => setHistoryNodeId(null)}><X className="h-4 w-4" /></button>
            </div>
            {!historyRuns.length ? (
              <p className="mt-4 rounded-md border border-studio-border bg-studio-bg/50 p-3 text-xs text-studio-muted">这个节点还没有运行记录。</p>
            ) : (
              <>
                <div className="mt-3 max-h-44 space-y-1 overflow-y-auto rounded-md border border-studio-border p-1">
                  {historyRuns.map((run) => (
                    <button key={run.id} type="button" onClick={() => setSelectedHistoryRunId(run.id)}
                      className={`nodrag nopan flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[10px] ${selectedHistoryRun?.id === run.id ? "bg-cyan-500/20 text-cyan-100" : "text-studio-muted hover:bg-white/5 hover:text-studio-text"}`}>
                      <span className="min-w-0 flex-1 truncate">{runStatusLabel(run.status)} · 第 {run.attempt} 次</span>
                      <span className="shrink-0">{formatRunDuration(run.duration_ms)}</span>
                      <span className="shrink-0">{formatRunTime(run.updated_at)}</span>
                    </button>
                  ))}
                </div>
                {selectedHistoryRun && (
                  <div className="mt-3 min-h-0 overflow-y-auto pr-1">
                    <div className="flex items-center gap-2 rounded-md border border-cyan-400/20 bg-cyan-950/20 px-2 py-2 text-[10px]">
                      <span className="font-semibold text-cyan-100">{runStatusLabel(selectedHistoryRun.status)}</span>
                      <span className="text-studio-muted">第 {selectedHistoryRun.attempt} 次</span>
                      <span className="ml-auto text-studio-muted">耗时 {formatRunDuration(selectedHistoryRun.duration_ms)}</span>
                    </div>
                    <div className="mt-2 grid grid-cols-2 gap-1 text-[9px] text-studio-muted">
                      <span>开始：{formatRunTime(selectedHistoryRun.created_at)}</span>
                      <span>更新：{formatRunTime(selectedHistoryRun.updated_at)}</span>
                    </div>
                    {selectedHistoryRun.error && (
                      <p className="mt-2 rounded-md border border-red-400/20 bg-red-950/20 p-2 text-[10px] text-red-200">{selectedHistoryRun.error}</p>
                    )}
                    {!!(selectedHistoryRun.input_references || []).length && (
                      <div className="mt-3 rounded-md border border-studio-border bg-studio-bg/40 px-2 py-2">
                        <p className="text-[10px] text-studio-text">输入版本 / 来源引用</p>
                        <div className="mt-1 space-y-1">
                          {(selectedHistoryRun.input_references || []).map((referenceId) => {
                            const reference = productionGraph.media_references.find((item) => item.id === referenceId);
                            return <div key={referenceId} className="truncate text-[9px] text-cyan-200/80" title={referenceId}>
                              {reference ? `${reference.source_id} · 版本 ${reference.version_id || "未指定"}` : referenceId}
                            </div>;
                          })}
                        </div>
                      </div>
                    )}
                    <details open className="mt-3 rounded-md border border-studio-border bg-studio-bg/40">
                      <summary className="cursor-pointer px-2 py-1.5 text-[10px] text-studio-text">生成配方 / 输入快照</summary>
                      <pre className="max-h-48 overflow-auto border-t border-studio-border px-2 py-2 font-mono text-[9px] leading-4 text-studio-muted">{JSON.stringify(selectedHistoryRun.input_snapshot, null, 2)}</pre>
                    </details>
                    <div className="mt-3 rounded-md border border-studio-border bg-studio-bg/40 px-2 py-2">
                      <p className="text-[10px] text-studio-text">输出版本 / 结果引用</p>
                      {!selectedHistoryRun.output_references.length ? (
                        <p className="mt-1 text-[9px] text-studio-muted">本次运行没有输出引用。</p>
                      ) : (
                        <div className="mt-1 space-y-1">
                          {selectedHistoryRun.output_references.map((reference) => {
                            const mediaReference = productionGraph.media_references.find((item) => item.id === reference);
                            const referenceUrl = mediaReference?.url || reference;
                            return (
                              <div key={reference} className="rounded border border-studio-border/70 bg-studio-bg/40 px-1.5 py-1">
                                <div className="flex items-center gap-1 text-[9px]">
                                  <code className="min-w-0 flex-1 truncate text-cyan-200/80" title={reference}>
                                    {mediaReference?.version_id ? `版本 ${mediaReference.version_id}` : reference}
                                  </code>
                                  {canOpenRunReference(referenceUrl) ? (
                                    <a className="shrink-0 text-cyan-200 underline hover:text-cyan-100" href={referenceUrl} target="_blank" rel="noreferrer">打开</a>
                                  ) : (
                                    <button type="button" className="nodrag nopan shrink-0 text-cyan-200 underline hover:text-cyan-100"
                                      onClick={() => { void navigator.clipboard?.writeText(referenceUrl); setGraphActionError("结果引用已复制"); }}>复制</button>
                                  )}
                                </div>
                                {historyOutputKind === "image" && (
                                  <button type="button" className="nodrag nopan mt-1 rounded bg-violet-500/15 px-1.5 py-1 text-[8px] text-violet-100 hover:bg-violet-500/25"
                                    onClick={() => beginHandoff(reference, "shot")}>送入分镜</button>
                                )}
                                {historyOutputKind && (
                                  <button type="button" className="nodrag nopan ml-1 mt-1 rounded bg-emerald-500/15 px-1.5 py-1 text-[8px] text-emerald-100 hover:bg-emerald-500/25"
                                    onClick={() => beginHandoff(reference, "timeline")}>送入时间线</button>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                    {handoff && (
                      <div className="mt-3 rounded-md border border-amber-400/30 bg-amber-950/15 px-2 py-2">
                        <div className="flex items-center gap-2">
                          <p className="flex-1 text-[10px] font-semibold text-amber-100">审核结果 → {handoff.mode === "shot" ? "分镜" : "时间线"}</p>
                          <button type="button" className="nodrag nopan text-[9px] text-studio-muted hover:text-studio-text"
                            onClick={() => { setHandoff(null); setHandoffMessage(""); }}>取消</button>
                        </div>
                        {handoff.mode === "shot" ? (
                          <select value={handoffShotId} onChange={(event) => setHandoffShotId(event.target.value)}
                            className="mt-2 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-amber-400">
                            <option value="">选择接收镜头</option>
                            {shots.filter((shot) => !shot.hidden).map((shot) => <option key={shot.id} value={shot.id}>{shot.name}</option>)}
                          </select>
                        ) : <p className="mt-1 text-[9px] leading-4 text-studio-muted">将追加到当前项目的第一条{historyOutputKind === "audio" ? "音频" : "视频"}轨道末尾；会保留画布运行和版本引用。</p>}
                        {handoffMessage && <p className="mt-2 text-[9px] text-amber-100">{handoffMessage}</p>}
                        <button type="button" disabled={handoffBusy || (handoff.mode === "shot" && !handoffShotId)}
                          className="nodrag nopan mt-2 rounded bg-amber-500/20 px-2 py-1.5 text-[9px] text-amber-100 hover:bg-amber-500/30 disabled:cursor-not-allowed disabled:opacity-40"
                          onClick={() => void applyHandoff()}>{handoffBusy ? "写入中…" : "确认送入"}</button>
                      </div>
                    )}
                    {['failed', 'cancelled', 'skipped'].includes(selectedHistoryRun.status) && (
                      <button type="button" className="nodrag nopan mt-3 rounded-md bg-cyan-500/20 px-3 py-1.5 text-[10px] text-cyan-100 hover:bg-cyan-500/30"
                        onClick={() => void controlGraphRun(selectedHistoryRun.id, "retry")}>重试本次运行</button>
                    )}
                  </div>
                )}
              </>
            )}
          </aside>
        )}
        {loaded && visibleNodes.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="rounded-xl border border-studio-border bg-studio-panel/90 px-5 py-4 text-center shadow-xl">
              <p className="text-sm font-medium text-studio-text">{nodes.length ? "当前没有可见节点" : "画布还是空的"}</p>
              <p className="mt-1 text-xs text-studio-muted">{nodes.length ? "请调整筛选条件或展开画布分组。" : "导入素材、创建场景、拆分镜头或添加工作节点后，它们会自动出现在这里。"}</p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function ProductionCanvas(props: Props) {
  const [projectShots, setProjectShots] = useState(props.shots);

  useEffect(() => {
    if (!props.active) return;
    let current = true;
    fetchShots(props.projectId)
      .then((allShots) => {
        if (current) setProjectShots(allShots);
      })
      .catch((error) => {
        console.error("Could not load all project shots for the canvas:", error);
      });
    return () => { current = false; };
  }, [props.active, props.projectId]);

  useEffect(() => () => props.onDirtyChange?.(false), [props.onDirtyChange]);

  return (
    <ReactFlowProvider>
      <CanvasInner {...props} shots={projectShots} />
    </ReactFlowProvider>
  );
}
