"use client";

import { useEffect, useMemo, useState } from "react";
import {
  applySyncMapping,
  createSyncMapping,
  deleteSyncMapping,
  listSyncMappings,
  scanSyncMapping,
  type SyncDirection,
  type SyncMapping,
  type SyncResolution,
  type SyncScan,
  type SyncScanRecord,
} from "@/lib/api";
import { AlertTriangle, Check, CloudCog, Loader2, Plus, RefreshCw, ScanSearch, Trash2, X } from "lucide-react";

interface SyncPanelProps {
  projectId: string;
  onClose: () => void;
}

const directionLabels: Record<SyncDirection, string> = {
  bidirectional: "双向（遇到冲突逐文件决定）",
  source_to_target: "本地 → NAS",
  target_to_source: "NAS → 本地",
};

const statusLabels: Record<SyncScanRecord["status"], string> = {
  identical: "一致",
  source_only: "仅源端",
  target_only: "仅目标端",
  source_changed: "源端变更",
  target_changed: "目标端变更",
  conflict: "双端冲突",
  missing: "缺失",
};

function defaultResolution(record: SyncScanRecord): SyncResolution {
  return record.recommended || "skip";
}

function shortHash(value: string | undefined) {
  return value ? `${value.slice(0, 10)}…` : "—";
}

export function SyncPanel({ projectId, onClose }: SyncPanelProps) {
  const [mappings, setMappings] = useState<SyncMapping[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [scan, setScan] = useState<SyncScan | null>(null);
  const [resolutions, setResolutions] = useState<Record<string, SyncResolution>>({});
  const [name, setName] = useState("素材同步");
  const [sourceRoot, setSourceRoot] = useState("");
  const [targetRoot, setTargetRoot] = useState("");
  const [direction, setDirection] = useState<SyncDirection>("bidirectional");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selected = useMemo(() => mappings.find((mapping) => mapping.id === selectedId) || null, [mappings, selectedId]);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await listSyncMappings(projectId);
      setMappings(response.mappings);
      setSelectedId((current) => current && response.mappings.some((mapping) => mapping.id === current) ? current : response.mappings[0]?.id || null);
      if (response.mappings.length === 0) setScan(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "同步映射加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // The modal owns its data lifecycle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const create = async () => {
    if (!name.trim() || !sourceRoot.trim() || !targetRoot.trim()) {
      setError("请填写名称、源目录和目标目录");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const mapping = await createSyncMapping(projectId, {
        name: name.trim(),
        source_root: sourceRoot.trim(),
        target_root: targetRoot.trim(),
        direction,
        include_globs: ["**"],
        exclude_globs: [],
        enabled: true,
      });
      setMappings((current) => [...current, mapping]);
      setSelectedId(mapping.id);
      setScan(null);
      setSourceRoot("");
      setTargetRoot("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建同步映射失败");
    } finally {
      setBusy(false);
    }
  };

  const scanMapping = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const nextScan = await scanSyncMapping(projectId, selected.id);
      setScan(nextScan);
      setResolutions(Object.fromEntries(nextScan.records.map((record) => [record.relative_path, defaultResolution(record)])));
    } catch (err) {
      setError(err instanceof Error ? err.message : "同步扫描失败");
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!selected || !scan) return;
    setBusy(true);
    setError(null);
    try {
      await applySyncMapping(
        projectId,
        selected.id,
        scan.scan_id,
        scan.records.map((record) => ({ relative_path: record.relative_path, resolution: resolutions[record.relative_path] || "skip" })),
      );
      await scanMapping();
    } catch (err) {
      setError(err instanceof Error ? err.message : "应用同步计划失败；请重新扫描");
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!selected || !window.confirm(`删除映射“${selected.name}”？不会删除任何文件。`)) return;
    setBusy(true);
    setError(null);
    try {
      await deleteSyncMapping(projectId, selected.id);
      setMappings((current) => current.filter((mapping) => mapping.id !== selected.id));
      setSelectedId(null);
      setScan(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除同步映射失败");
    } finally {
      setBusy(false);
    }
  };

  const counts = scan ? Object.entries(scan.counts).map(([key, value]) => `${statusLabels[key as SyncScanRecord["status"]] || key} ${value}`).join(" · ") : "扫描后显示差异";

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={onClose}>
      <div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-6xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-studio-border">
          <div className="flex items-center gap-2">
            <CloudCog className="w-4 h-4 text-studio-accent" />
            <div>
              <h2 className="text-sm font-semibold">本地 / NAS 素材同步</h2>
              <p className="text-[10px] text-studio-muted">{projectId} · SHA-256 差异扫描 · 永不自动删除文件</p>
            </div>
          </div>
          <button onClick={onClose} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button>
        </div>

        <div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">
          <div className="flex items-start gap-2 p-2.5 rounded border border-amber-500/30 bg-amber-500/10 text-[10px] text-amber-200">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <span>同步只会复制你明确选择的文件；不会删除源端、目标端或映射配置之外的文件。双端都变化的文件默认跳过。</span>
          </div>
          {error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}

          <div className="grid grid-cols-1 lg:grid-cols-[280px_1fr] gap-4">
            <section className="border border-studio-border rounded-lg p-3 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold">同步映射</h3>
                <span className="text-[10px] text-studio-muted">{mappings.length} 个</span>
              </div>
              {loading ? <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-3.5 h-3.5 animate-spin" />加载中…</div> : (
                <div className="space-y-1.5">
                  {mappings.map((mapping) => (
                    <button key={mapping.id} onClick={() => { setSelectedId(mapping.id); setScan(null); }} className={`w-full text-left p-2 rounded border ${selectedId === mapping.id ? "border-studio-accent bg-studio-accent/10" : "border-studio-border hover:border-studio-accent/40"}`}>
                      <div className="flex items-center justify-between gap-2"><span className="text-xs font-medium truncate">{mapping.name}</span><span className={`text-[9px] ${mapping.enabled ? "text-green-400" : "text-studio-muted"}`}>{mapping.enabled ? "启用" : "停用"}</span></div>
                      <div className="text-[9px] text-studio-muted mt-1 truncate">{mapping.source_root}</div>
                      <div className="text-[9px] text-studio-muted truncate">→ {mapping.target_root}</div>
                    </button>
                  ))}
                  {!mappings.length && <p className="text-[10px] text-studio-muted">还没有映射。</p>}
                </div>
              )}
              <div className="border-t border-studio-border pt-3 space-y-2">
                <h4 className="text-[10px] font-semibold flex items-center gap-1"><Plus className="w-3 h-3" />新增映射</h4>
                <input value={name} onChange={(event) => setName(event.target.value)} placeholder="名称" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
                <input value={sourceRoot} onChange={(event) => setSourceRoot(event.target.value)} placeholder="源目录绝对路径" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
                <input value={targetRoot} onChange={(event) => setTargetRoot(event.target.value)} placeholder="目标目录绝对路径" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
                <select value={direction} onChange={(event) => setDirection(event.target.value as SyncDirection)} className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent">
                  {Object.entries(directionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
                <button onClick={() => void create()} disabled={busy} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-studio-accent text-white text-xs disabled:opacity-40"><Plus className="w-3 h-3" />创建映射</button>
              </div>
            </section>

            <section className="border border-studio-border rounded-lg p-3 min-w-0">
              <div className="flex items-center justify-between gap-2 mb-3">
                <div className="min-w-0"><h3 className="text-xs font-semibold truncate">{selected ? selected.name : "请选择映射"}</h3><p className="text-[10px] text-studio-muted truncate">{selected ? directionLabels[selected.direction] : "先创建或选择一个同步映射"} · {counts}</p></div>
                <div className="flex gap-1.5 shrink-0">
                  {selected && <button onClick={() => void scanMapping()} disabled={busy || !selected.enabled} className="inline-flex items-center gap-1 px-2 py-1 rounded bg-studio-accent text-white text-[10px] disabled:opacity-40"><ScanSearch className="w-3 h-3" />重新扫描</button>}
                  {selected && <button onClick={() => void remove()} disabled={busy} className="p-1.5 rounded text-studio-muted hover:text-red-300 hover:bg-red-500/10 disabled:opacity-40" title="删除映射（不删文件）"><Trash2 className="w-3.5 h-3.5" /></button>}
                </div>
              </div>
              {!scan ? <div className="h-48 flex flex-col items-center justify-center gap-2 text-xs text-studio-muted"><RefreshCw className="w-6 h-6 opacity-40" /><span>点击“重新扫描”生成差异清单。</span></div> : (
                <>
                  <div className="max-h-[46vh] overflow-auto border border-studio-border rounded">
                    <table className="w-full text-[10px]">
                      <thead className="sticky top-0 bg-studio-panel border-b border-studio-border"><tr><th className="text-left px-2 py-1.5">相对路径</th><th className="text-left px-2 py-1.5">状态</th><th className="text-left px-2 py-1.5">源端</th><th className="text-left px-2 py-1.5">目标端</th><th className="text-left px-2 py-1.5">处理</th></tr></thead>
                      <tbody>
                        {scan.records.map((record) => <tr key={record.relative_path} className="border-b border-studio-border/50 last:border-0"><td className="px-2 py-1.5 max-w-[260px] truncate" title={record.relative_path}>{record.relative_path}</td><td className={`px-2 py-1.5 ${record.status === "conflict" ? "text-amber-300" : record.status === "identical" ? "text-green-400" : "text-studio-muted"}`}>{statusLabels[record.status]}</td><td className="px-2 py-1.5 text-studio-muted">{shortHash(record.source?.sha256)}</td><td className="px-2 py-1.5 text-studio-muted">{shortHash(record.target?.sha256)}</td><td className="px-2 py-1.5"><select value={resolutions[record.relative_path] || "skip"} onChange={(event) => setResolutions((current) => ({ ...current, [record.relative_path]: event.target.value as SyncResolution }))} className="bg-studio-bg border border-studio-border rounded px-1.5 py-1 text-[10px] focus:outline-none focus:border-studio-accent"><option value="skip">跳过</option><option value="source_to_target">源端 → 目标端</option><option value="target_to_source">目标端 → 源端</option></select></td></tr>)}
                        {!scan.records.length && <tr><td colSpan={5} className="px-2 py-8 text-center text-studio-muted">没有匹配文件。</td></tr>}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex items-center justify-between mt-3"><p className="text-[10px] text-studio-muted">扫描时间：{new Date(scan.created_at).toLocaleString()} · 状态以应用前的哈希为准</p><button onClick={() => void apply()} disabled={busy || !scan.records.length} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-emerald-600 text-white text-xs disabled:opacity-40"><Check className="w-3 h-3" />应用选择</button></div>
                </>
              )}
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
