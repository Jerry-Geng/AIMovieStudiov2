"use client";

import { useEffect, useState } from "react";
import {
  compareProjectSnapshot,
  createProjectSnapshot,
  fetchProjectCosts,
  listProjectAudit,
  listProjectSnapshots,
  restoreProjectSnapshot,
  type ProjectAuditEvent,
  type ProjectCostResponse,
  type ProjectSnapshot,
  type SnapshotCompareResponse,
} from "@/lib/api";
import { Archive, Check, History, Loader2, RotateCcw, Save, X } from "lucide-react";

interface ProjectHistoryPanelProps {
  projectId: string;
  onClose: () => void;
}

function shortHash(value: string) {
  return value ? `${value.slice(0, 10)}…` : "—";
}

function formatBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

export function ProjectHistoryPanel({ projectId, onClose }: ProjectHistoryPanelProps) {
  const [snapshots, setSnapshots] = useState<ProjectSnapshot[]>([]);
  const [audit, setAudit] = useState<ProjectAuditEvent[]>([]);
  const [costs, setCosts] = useState<ProjectCostResponse | null>(null);
  const [currentHash, setCurrentHash] = useState("");
  const [compare, setCompare] = useState<SnapshotCompareResponse | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [label, setLabel] = useState("");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [snapshotResponse, auditResponse, costResponse] = await Promise.all([
        listProjectSnapshots(projectId),
        listProjectAudit(projectId),
        fetchProjectCosts(projectId),
      ]);
      setSnapshots(snapshotResponse.snapshots);
      setCurrentHash(snapshotResponse.current_state_hash);
      setAudit(auditResponse.events);
      setCosts(costResponse);
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目历史加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // The modal owns its data lifecycle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const saveSnapshot = async () => {
    setBusy(true);
    setError(null);
    try {
      await createProjectSnapshot(projectId, label.trim() || "手动版本", note.trim());
      setLabel("");
      setNote("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建项目版本失败");
    } finally {
      setBusy(false);
    }
  };

  const inspectSnapshot = async (snapshot: ProjectSnapshot) => {
    setBusy(true);
    setSelectedId(snapshot.id);
    setError(null);
    try {
      setCompare(await compareProjectSnapshot(projectId, snapshot.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "版本比较失败");
    } finally {
      setBusy(false);
    }
  };

  const restore = async () => {
    if (!selectedId || !compare) return;
    if (!window.confirm("恢复会先创建当前项目的安全快照，并只恢复 JSON 项目元数据；新增文件会保留。继续吗？")) return;
    setBusy(true);
    setError(null);
    try {
      await restoreProjectSnapshot(projectId, selectedId, compare.current_state_hash);
      setCompare(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "恢复项目版本失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={onClose}>
      <div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-5xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-studio-border">
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-studio-accent" />
            <div>
              <h2 className="text-sm font-semibold">Project versions & audit</h2>
              <p className="text-[10px] text-studio-muted">{projectId} · metadata-only snapshots · current {shortHash(currentHash)}</p>
            </div>
          </div>
          <button onClick={onClose} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button>
        </div>

        <div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">
          {error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}
          {loading ? (
            <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-4 h-4 animate-spin" />加载项目历史…</div>
          ) : (
            <>
              <div className="grid grid-cols-1 lg:grid-cols-[1fr_1.4fr] gap-4">
                <section className="border border-studio-border rounded-lg p-3">
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="text-xs font-semibold flex items-center gap-1.5"><Archive className="w-3.5 h-3.5 text-studio-accent" />版本快照</h3>
                    <span className="text-[10px] text-studio-muted">{snapshots.length} 个</span>
                  </div>
                  <div className="space-y-2 mb-3">
                    <input value={label} onChange={(event) => setLabel(event.target.value)} placeholder="版本名称" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
                    <input value={note} onChange={(event) => setNote(event.target.value)} placeholder="备注（可选）" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
                    <button onClick={() => void saveSnapshot()} disabled={busy} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-studio-accent text-white text-xs disabled:opacity-40"><Save className="w-3 h-3" />保存当前版本</button>
                  </div>
                  <div className="space-y-1.5">
                    {snapshots.map((snapshot) => (
                      <button key={snapshot.id} onClick={() => void inspectSnapshot(snapshot)} className={`w-full text-left p-2 rounded border transition-colors ${selectedId === snapshot.id ? "border-studio-accent bg-studio-accent/10" : "border-studio-border hover:border-studio-accent/40"}`}>
                        <div className="flex items-center justify-between gap-2"><span className="text-xs font-medium truncate">{snapshot.label || snapshot.id}</span><span className="text-[9px] text-studio-muted">{snapshot.files.length} 文件</span></div>
                        <div className="text-[9px] text-studio-muted mt-0.5">{new Date(snapshot.created_at).toLocaleString()} · {shortHash(snapshot.state_hash)}</div>
                        {snapshot.note && <div className="text-[10px] text-studio-muted mt-1 truncate">{snapshot.note}</div>}
                      </button>
                    ))}
                    {snapshots.length === 0 && <p className="text-[10px] text-studio-muted">还没有项目版本。</p>}
                  </div>
                </section>

                <section className="border border-studio-border rounded-lg p-3">
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="text-xs font-semibold">版本比较</h3>
                    {compare && <button onClick={() => void restore()} disabled={busy || compare.matches} className="inline-flex items-center gap-1 px-2 py-1 rounded bg-amber-600/80 text-white text-[10px] disabled:opacity-40"><RotateCcw className="w-3 h-3" />恢复该版本</button>}
                  </div>
                  {!compare ? <p className="text-[10px] text-studio-muted">选择一个版本查看与当前项目的差异。</p> : (
                    <div className="space-y-2 text-[10px]">
                      <div className={`flex items-center gap-1.5 ${compare.matches ? "text-green-400" : "text-yellow-400"}`}>{compare.matches ? <Check className="w-3 h-3" /> : <Archive className="w-3 h-3" />}{compare.matches ? "当前项目已匹配该版本" : "当前项目与该版本存在差异"}</div>
                      <p className="text-studio-muted">快照：{shortHash(compare.snapshot_state_hash)} · 当前：{shortHash(compare.current_state_hash)}</p>
                      {!compare.matches && <>
                        <p>新增：{compare.added.length ? compare.added.join(", ") : "无"}</p>
                        <p>删除：{compare.removed.length ? compare.removed.join(", ") : "无"}</p>
                        <p>修改：{compare.changed.length ? compare.changed.join(", ") : "无"}</p>
                        <p className="text-studio-muted pt-1">恢复只写回快照中的 JSON；当前多出的文件会保留，媒体文件不会复制。</p>
                      </>}
                    </div>
                  )}
                </section>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <section className="border border-studio-border rounded-lg p-3">
                  <h3 className="text-xs font-semibold mb-2">审计记录</h3>
                  <div className="max-h-48 overflow-auto space-y-1">
                    {audit.map((event) => <div key={event.id} className="text-[10px] border-b border-studio-border/50 pb-1"><span className="text-studio-accent">{event.action}</span> · {event.actor.username} · {event.status_code ?? "—"}<div className="text-studio-muted">{new Date(event.created_at).toLocaleString()} · {event.path}</div></div>)}
                    {audit.length === 0 && <p className="text-[10px] text-studio-muted">暂无审计记录。</p>}
                  </div>
                </section>
                <section className="border border-studio-border rounded-lg p-3">
                  <h3 className="text-xs font-semibold mb-2">生成资源汇总</h3>
                  {costs && <div className="grid grid-cols-2 gap-2 text-[10px]"><div>任务：{costs.totals.jobs}</div><div>完成：{costs.totals.completed}</div><div>失败：{costs.totals.failed}</div><div>计算秒：{costs.totals.compute_seconds.toFixed(1)}</div><div>墙钟秒：{costs.totals.wall_clock_seconds.toFixed(1)}</div></div>}
                  <p className="text-[9px] text-studio-muted mt-2">仅汇总任务账本中已登记的预估/实际资源，不把本地任务伪装成云端费用。</p>
                </section>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
