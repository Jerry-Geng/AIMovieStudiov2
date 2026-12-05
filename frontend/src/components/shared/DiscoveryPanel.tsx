"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Clock3,
  Copy,
  Database,
  ExternalLink,
  FileJson,
  FolderSearch,
  Link2,
  Loader2,
  RefreshCw,
  Search,
  Upload,
  X,
} from "lucide-react";
import {
  bindDiscoveryReference,
  fetchProjectDiscovery,
  importDiscoveredTemplate,
  markDiscoveryRecent,
  type DiscoveryResult,
  type SceneResponse,
  type ShotResponse,
} from "@/lib/api";
import type { WorkspaceNotify } from "@/components/shared/WorkspaceFeedback";

type Props = {
  projectId: string;
  selectedSceneId: string | null;
  selectedShotId: string | null;
  scenes: SceneResponse[];
  shots: ShotResponse[];
  onClose: () => void;
  onOpenSource: (item: DiscoveryResult) => void;
  onNotify?: WorkspaceNotify;
};

const KIND_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "全部来源" },
  { value: "asset", label: "项目素材" },
  { value: "world_card", label: "角色 / 地点 / 道具卡" },
  { value: "workflow_template", label: "工作流模板" },
  { value: "mapping", label: "本地 / NAS 映射" },
  { value: "file", label: "映射目录文件" },
];

const KIND_LABELS: Record<string, string> = {
  asset: "素材",
  world_card: "世界卡",
  workflow_template: "模板",
  mapping: "映射",
  file: "文件",
};

function formatBytes(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  return `${(value / 1024 / 1024 / 1024).toFixed(1)} GB`;
}

function targetLabel(type: "scene" | "shot"): string {
  return type === "scene" ? "场景" : "镜头";
}

function isBindable(item: DiscoveryResult): boolean {
  return item.actions.includes("bind_scene") || item.actions.includes("bind_shot");
}

export function DiscoveryPanel({
  projectId,
  selectedSceneId,
  selectedShotId,
  scenes,
  shots,
  onClose,
  onOpenSource,
  onNotify,
}: Props) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const [recentOnly, setRecentOnly] = useState(false);
  const [results, setResults] = useState<DiscoveryResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [targetType, setTargetType] = useState<"scene" | "shot">(selectedShotId ? "shot" : "scene");
  const [targetId, setTargetId] = useState(selectedShotId || selectedSceneId || "");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await fetchProjectDiscovery(projectId, { query, kind, recentOnly, limit: 120 });
      setResults(response.results);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法加载本地发现结果");
    } finally {
      setLoading(false);
    }
  }, [kind, projectId, query, recentOnly]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (targetType === "shot" && selectedShotId) setTargetId(selectedShotId);
    if (targetType === "scene" && selectedSceneId) setTargetId(selectedSceneId);
  }, [selectedSceneId, selectedShotId, targetType]);

  const targets = useMemo(() => targetType === "shot"
    ? shots.filter((shot) => !shot.hidden).map((shot) => ({ id: shot.id, name: shot.name || shot.id }))
    : scenes.map((scene) => ({ id: scene.id, name: scene.name || scene.id })), [scenes, shots, targetType]);

  const recordRecent = async (item: DiscoveryResult, action: string) => {
    await markDiscoveryRecent(projectId, item.id, item.kind, action);
  };

  const openSource = async (item: DiscoveryResult) => {
    setBusyId(item.id);
    setError("");
    try {
      await recordRecent(item, "open");
      onNotify?.(`已记录来源：${item.title}`);
      onOpenSource(item);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法记录最近使用项");
    } finally {
      setBusyId(null);
    }
  };

  const bindItem = async (item: DiscoveryResult) => {
    if (!targetId) {
      setError(`请先选择要绑定的${targetLabel(targetType)}`);
      return;
    }
    setBusyId(item.id);
    setError("");
    setMessage("");
    try {
      await bindDiscoveryReference(projectId, item.id, targetType, targetId);
      setMessage(`${item.title} 已绑定到${targetLabel(targetType)}`);
      onNotify?.(`${item.title} 已绑定到${targetLabel(targetType)}`, "success");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "绑定失败");
    } finally {
      setBusyId(null);
    }
  };

  const importTemplate = async (item: DiscoveryResult) => {
    setBusyId(item.id);
    setError("");
    setMessage("");
    try {
      const result = await importDiscoveredTemplate(projectId, item.id, { name: item.title });
      await recordRecent(item, "import_template");
      const summary = result.summary as { name?: string; current_version?: number } | undefined;
      setMessage(`已导入模板 ${summary?.name || item.title} · v${summary?.current_version || 1}`);
      onNotify?.(`已导入模板 ${summary?.name || item.title}`, "success");
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "模板导入失败");
    } finally {
      setBusyId(null);
    }
  };

  const copyReference = async (item: DiscoveryResult) => {
    const value = item.path || item.id;
    try {
      await navigator.clipboard?.writeText(value);
      await recordRecent(item, "copy_reference");
      setMessage("引用路径已复制");
      onNotify?.("引用路径已复制", "success");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法复制引用路径");
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 p-4 sm:p-8">
      <div className="flex max-h-[calc(100vh-2rem)] w-full max-w-5xl flex-col overflow-hidden rounded-xl border border-studio-border bg-studio-panel shadow-2xl">
        <div className="flex items-center gap-3 border-b border-studio-border px-4 py-3">
          <FolderSearch className="h-4 w-4 text-studio-accent" />
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold">本地素材与工作流发现</h2>
            <p className="text-[10px] text-studio-muted">只检索项目元数据、文件名和 stat 信息；不会打开媒体内容。</p>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg p-1.5 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" title="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid gap-2 border-b border-studio-border bg-studio-bg/30 p-3 md:grid-cols-[1fr_180px_auto_auto]">
          <label className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-studio-muted" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") void load(); }}
              placeholder="搜索名称、标签、路径或模板 ID"
              className="w-full rounded-lg border border-studio-border bg-studio-panel py-1.5 pl-7 pr-2 text-xs text-studio-text outline-none focus:border-studio-accent"
            />
          </label>
          <select value={kind} onChange={(event) => setKind(event.target.value)} className="rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text">
            {KIND_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
          <button type="button" onClick={() => setRecentOnly((current) => !current)} className={`flex items-center justify-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs ${recentOnly ? "border-studio-accent bg-studio-accent/10 text-studio-accent" : "border-studio-border text-studio-muted hover:text-studio-text"}`}>
            <Clock3 className="h-3.5 w-3.5" />最近使用
          </button>
          <button type="button" onClick={() => void load()} disabled={loading} className="flex items-center justify-center gap-1 rounded-lg border border-studio-border px-2.5 py-1.5 text-xs text-studio-muted hover:text-studio-text disabled:opacity-40" title="刷新">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />刷新
          </button>
        </div>

        <div className="grid gap-2 border-b border-studio-border bg-studio-bg/20 px-3 py-2 md:grid-cols-[auto_180px_1fr] md:items-center">
          <div className="flex items-center gap-1.5 text-[10px] text-studio-muted"><Link2 className="h-3.5 w-3.5" />快速引用目标</div>
          <select value={targetType} onChange={(event) => { const next = event.target.value as "scene" | "shot"; setTargetType(next); setTargetId(next === "shot" ? selectedShotId || "" : selectedSceneId || ""); }} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text">
            <option value="scene">绑定到场景</option>
            <option value="shot">绑定到镜头</option>
          </select>
          <select value={targetId} onChange={(event) => setTargetId(event.target.value)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text">
            <option value="">选择目标…</option>
            {targets.map((target) => <option key={target.id} value={target.id}>{target.name} · {target.id}</option>)}
          </select>
        </div>

        {(error || message) && <div className={`border-b px-4 py-2 text-[10px] ${error ? "border-studio-danger/30 bg-studio-danger/5 text-studio-danger" : "border-green-500/20 bg-green-500/5 text-green-400"}`}>{error || message}</div>}

        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />正在检索本地来源…</div>
          ) : results.length === 0 ? (
            <div className="rounded-lg border border-dashed border-studio-border px-4 py-12 text-center text-xs text-studio-muted">没有匹配的本地来源。映射目录文件需要输入搜索词后扫描。</div>
          ) : (
            <div className="grid gap-2 lg:grid-cols-2">
              {results.map((item) => {
                const busy = busyId === item.id;
                const canImport = item.actions.includes("import_template");
                return (
                  <article key={item.id} className="rounded-lg border border-studio-border bg-studio-bg/30 p-3">
                    <div className="flex items-start gap-2">
                      <div className="mt-0.5 rounded bg-studio-accent/10 p-1.5 text-studio-accent">
                        {item.kind === "file" ? <FileJson className="h-3.5 w-3.5" /> : item.kind === "mapping" ? <Database className="h-3.5 w-3.5" /> : <FolderSearch className="h-3.5 w-3.5" />}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <h3 className="truncate text-xs font-medium" title={item.title}>{item.title}</h3>
                          <span className="shrink-0 rounded bg-studio-panel px-1.5 py-0.5 text-[9px] text-studio-muted">{KIND_LABELS[item.kind] || item.kind}</span>
                          {item.recent_at && <span className="shrink-0 text-[9px] text-studio-accent">最近</span>}
                        </div>
                        <p className="mt-0.5 truncate text-[10px] text-studio-muted" title={item.subtitle}>{item.subtitle}</p>
                        {item.path && <p className="mt-1 truncate font-mono text-[9px] text-studio-muted/70" title={item.path}>{item.path}{item.size_bytes !== null ? ` · ${formatBytes(item.size_bytes)}` : ""}</p>}
                        {item.description && <p className="mt-1 line-clamp-2 text-[10px] leading-relaxed text-studio-muted">{item.description}</p>}
                      </div>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <button type="button" onClick={() => void openSource(item)} disabled={busy} className="flex items-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40"><ExternalLink className="h-3 w-3" />打开来源</button>
                      {isBindable(item) && <button type="button" onClick={() => void bindItem(item)} disabled={busy || !targetId} className="flex items-center gap-1 rounded border border-studio-accent/40 px-2 py-1 text-[10px] text-studio-accent hover:bg-studio-accent/10 disabled:opacity-40"><Link2 className="h-3 w-3" />绑定到当前目标</button>}
                      {canImport && <button type="button" onClick={() => void importTemplate(item)} disabled={busy} className="flex items-center gap-1 rounded border border-green-500/30 px-2 py-1 text-[10px] text-green-400 hover:bg-green-500/10 disabled:opacity-40"><Upload className="h-3 w-3" />导入模板</button>}
                      {item.path && <button type="button" onClick={() => void copyReference(item)} disabled={busy} className="flex items-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40"><Copy className="h-3 w-3" />复制路径</button>}
                      {busy && <Loader2 className="h-3 w-3 animate-spin text-studio-muted" />}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
