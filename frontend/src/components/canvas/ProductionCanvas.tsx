"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow,
  ReactFlowProvider, type Connection, type Edge, type Node, type OnEdgesChange,
  type NodeProps, type NodeTypes, useNodesState, useReactFlow,
} from "@xyflow/react";
import { StickyNote, Trash2 } from "lucide-react";
import {
  fetchCanvasState, fetchShots, saveCanvasState, type AssetResponse, type CanvasManualEdge,
  type CanvasViewport, type ProjectCanvasState, type SceneResponse, type ShotResponse,
} from "@/lib/api";

type NodeData = {
  kind: "asset" | "scene" | "shot" | "note";
  title: string;
  subtitle?: string;
  description?: string | null;
  status?: string;
  noteId?: string;
  text?: string;
  onOpen?: () => void;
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
};

const EMPTY: ProjectCanvasState = {
  graph: { schema_version: 1, nodes: [], connections: [], runs: [], media_references: [] },
  positions: {}, notes: [], edges: [], viewport: { x: 0, y: 0, zoom: 1 },
};

function ProductionNodeView({ data, selected }: NodeProps<CanvasNode>) {
  const note = data.kind === "note";
  const label = data.kind === "asset" ? "素材" : data.kind === "scene" ? "场景" : data.kind === "shot" ? "镜头" : "便笺";
  return (
    <div
      onDoubleClick={note ? undefined : data.onOpen}
      className={"relative min-w-[220px] max-w-[280px] rounded-xl border bg-studio-panel shadow-xl " +
        (selected ? "border-studio-accent ring-2 ring-studio-accent/20 " : "border-studio-border ") +
        (note ? "w-[260px] border-amber-400/40 bg-amber-950/30" : "")}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-2 !border-studio-bg !bg-studio-accent" />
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
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-2 !border-studio-bg !bg-studio-accent" />
    </div>
  );
}

const nodeTypes: NodeTypes = { production: ProductionNodeView };

function CanvasInner({ projectId, assets, scenes, shots, onOpenNode }: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>([]);
  const [manualEdges, setManualEdges] = useState<CanvasManualEdge[]>([]);
  const [viewport, setViewportState] = useState<CanvasViewport>(EMPTY.viewport);
  const [loaded, setLoaded] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const saved = useRef<ProjectCanvasState>(EMPTY);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const saveRevision = useRef(0);
  const { setViewport } = useReactFlow();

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
    setNodes([]);
    setManualEdges([]);
    setViewportState(EMPTY.viewport);
    fetchCanvasState(projectId).then((state) => {
      if (!active) return;
      saved.current = { ...EMPTY, ...state };
      setManualEdges(saved.current.edges || []);
      setViewportState(saved.current.viewport || EMPTY.viewport);
      setViewport(saved.current.viewport || EMPTY.viewport);
    }).catch((error) => {
      if (!active) return;
      saved.current = EMPTY;
      setManualEdges([]);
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
          data: { kind: "asset", title: asset.name, subtitle: type, description: asset.description, onOpen: open("asset", asset.id) } });
      });

      let rowY = 70;
      const placed = new Set<string>();
      [...scenes].sort((a, b) => a.sequence_order - b.sequence_order).forEach((scene) => {
        const sceneShots = shots.filter((shot) => shot.scene_id === scene.id && !shot.hidden)
          .sort((a, b) => a.sequence_order - b.sequence_order);
        const sceneNodeId = "scene:" + scene.id;
        const subtitle = ["第" + (scene.sequence_order + 1) + "场", scene.mood, scene.time_of_day].filter(Boolean).join(" · ");
        result.push({ id: sceneNodeId, type: "production", position: position(sceneNodeId, { x: 420, y: rowY }),
          data: { kind: "scene", title: scene.name, subtitle, description: scene.description, onOpen: open("scene", scene.id) } });
        sceneShots.forEach((shot, index) => {
          const id = "shot:" + shot.id;
          placed.add(shot.id);
          result.push({ id, type: "production", position: position(id, { x: 800, y: rowY + index * 180 }),
            data: {
              kind: "shot", title: shot.name,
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
              kind: "shot", title: shot.name, subtitle: "未分配场景 · 镜头 " + (shot.sequence_order + 1),
              description: shot.description, status: shot.status, onOpen: open("shot", shot.id, null),
            } });
        });

      const currentNotes = current.filter((node) => node.data.kind === "note");
      const noteIds = new Set(currentNotes.map((node) => node.data.noteId));
      const notes: CanvasNode[] = currentNotes.map((node) => ({
        ...node, data: { ...node.data, onNoteChange: updateNote, onDeleteNote: deleteNote },
      }));
      (saved.current.notes || []).forEach((note, index) => {
        if (noteIds.has(note.id)) return;
        const id = "note:" + note.id;
        notes.push({ id, type: "production", position: positions[id] || { x: 1200, y: 70 + index * 190 },
          data: { kind: "note", title: "便笺", noteId: note.id, text: note.text, onNoteChange: updateNote, onDeleteNote: deleteNote } });
      });
      return [...result, ...notes];
    });
  }, [loaded, assets, scenes, shots, onOpenNode, updateNote, deleteNote, setNodes]);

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

  const validIds = useMemo(() => new Set(nodes.map((node) => node.id)), [nodes]);
  const visibleManual = useMemo(() => manualEdges.filter((edge) => validIds.has(edge.source) && validIds.has(edge.target)), [manualEdges, validIds]);
  const edges = useMemo<Edge[]>(() => [...autoEdges, ...visibleManual.map((edge) => ({
    id: "manual:" + edge.id, source: edge.source, target: edge.target, type: "smoothstep" as const,
    markerEnd: { type: MarkerType.ArrowClosed },
    style: { stroke: "#c084fc", strokeWidth: 1.8, strokeDasharray: "6 4" },
  }))], [autoEdges, visibleManual]);

  const connect = useCallback((connection: Connection) => {
    if (!connection.source || !connection.target || connection.source === connection.target) return;
    if ([...autoEdges, ...visibleManual].some((edge) => edge.source === connection.source && edge.target === connection.target)) return;
    const id = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36);
    setManualEdges((current) => [...current, { id, source: connection.source!, target: connection.target! }]);
  }, [autoEdges, visibleManual]);

  const edgesChanged = useCallback<OnEdgesChange<Edge>>((changes) => {
    const removed = new Set(changes.getByType("remove").map((change) => change.id));
    if (removed.size) setManualEdges((current) => current.filter((edge) => !removed.has("manual:" + edge.id)));
  }, []);

  const moveEnded = useCallback((_event: unknown, next: CanvasViewport) => setViewportState(next), []);

  const addNote = useCallback(() => {
    const id = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36);
    const bounds = document.querySelector(".production-canvas-flow")?.getBoundingClientRect();
    const position = {
      x: ((bounds?.width || 1000) / 2 - viewport.x) / viewport.zoom,
      y: ((bounds?.height || 700) / 2 - viewport.y) / viewport.zoom,
    };
    setNodes((current) => [...current, {
      id: "note:" + id, type: "production", position,
      data: { kind: "note", title: "便笺", noteId: id, text: "", onNoteChange: updateNote, onDeleteNote: deleteNote },
    }]);
  }, [deleteNote, updateNote, setNodes, viewport]);

  useEffect(() => {
    if (!loaded || loadError) return;
    const timer = setTimeout(async () => {
      const state: ProjectCanvasState = {
        graph: saved.current.graph || EMPTY.graph,
        positions: Object.fromEntries(nodes.map((node) => [node.id, node.position])),
        notes: nodes.filter((node) => node.data.kind === "note" && !!node.data.noteId)
          .map((node) => ({ id: node.data.noteId!, text: node.data.text || "" })),
        edges: manualEdges, viewport,
      };
      const revision = ++saveRevision.current;
      setSaveStatus("saving");
      const operation = saveQueue.current.catch(() => undefined).then(async () => {
        await saveCanvasState(projectId, state);
      });
      saveQueue.current = operation;
      try {
        await operation;
        if (revision === saveRevision.current) setSaveStatus("saved");
      } catch (error) {
        console.error("Failed to save canvas:", error);
        if (revision === saveRevision.current) setSaveStatus("error");
      }
    }, 650);
    return () => clearTimeout(timer);
  }, [loaded, loadError, nodes, manualEdges, viewport, projectId]);

  const status = saveStatus === "saving" ? "保存中…" : saveStatus === "saved" ? "已保存" :
    saveStatus === "error" ? "保存失败" : loaded ? "自动保存" : "读取中…";

  return (
    <div className="flex h-full min-h-0 flex-col bg-studio-bg">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-studio-border bg-studio-panel/50 px-3">
        <span className="text-xs font-semibold text-studio-text">项目画布</span>
        <span className="text-[10px] text-studio-muted">{assets.length} 素材 · {scenes.length} 场景 · {shots.filter((shot) => !shot.hidden).length} 镜头</span>
        <button type="button" onClick={addNote} className="ml-2 flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-studio-accent/50 hover:text-studio-accent">
          <StickyNote className="h-3 w-3" />添加便笺
        </button>
        {loadError ? (
          <span className="ml-auto flex items-center gap-2 text-[10px] text-studio-danger">
            读取失败：{loadError}
            <button type="button" onClick={() => setLoadAttempt((attempt) => attempt + 1)} className="underline hover:text-studio-text">重试</button>
          </span>
        ) : <span className="ml-auto text-[10px] text-studio-muted">{status}</span>}
      </div>
      <div className="relative min-h-0 flex-1">
        <ReactFlow
          className="production-canvas-flow" nodes={nodes} edges={edges} nodeTypes={nodeTypes}
          onNodesChange={onNodesChange} onEdgesChange={edgesChanged} onConnect={connect} onMoveEnd={moveEnded}
          fitView={false} minZoom={0.1} maxZoom={2.5} deleteKeyCode={null} proOptions={{ hideAttribution: false }}
        >
          <Background color="#5b6472" gap={22} size={1} />
          <Controls position="bottom-left" />
          <MiniMap position="bottom-right" pannable zoomable
            nodeColor={(node) => {
              const kind = (node.data as NodeData).kind;
              return kind === "note" ? "#b7791f" : kind === "shot" ? "#805ad5" : kind === "scene" ? "#3182ce" : "#38a169";
            }}
            maskColor="rgba(15, 18, 25, 0.72)" />
        </ReactFlow>
        {loaded && nodes.length === 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="rounded-xl border border-studio-border bg-studio-panel/90 px-5 py-4 text-center shadow-xl">
              <p className="text-sm font-medium text-studio-text">画布还是空的</p>
              <p className="mt-1 text-xs text-studio-muted">导入素材、创建场景或拆分镜头后，它们会自动出现在这里。</p>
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

  return (
    <ReactFlowProvider>
      <CanvasInner {...props} shots={projectShots} />
    </ReactFlowProvider>
  );
}
