"use client";

import { useEffect, useState } from "react";
import {
  createProjectBackup,
  downloadProjectBackup,
  listProjectBackups,
  restoreProjectBackup,
  type ProjectBackupSummary,
} from "@/lib/api";
import { Archive, Download, HardDrive, Loader2, RefreshCw, RotateCcw, ShieldCheck, X } from "lucide-react";

interface ProjectBackupPanelProps {
  projectId: string;
  onClose: () => void;
  onRestored?: () => Promise<void> | void;
}

function formatBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function ProjectBackupPanel({ projectId, onClose, onRestored }: ProjectBackupPanelProps) {
  const [backups, setBackups] = useState<ProjectBackupSummary[]>([]);
  const [includeMedia, setIncludeMedia] = useState(true);
  const [includeLedger, setIncludeLedger] = useState(true);
  const [label, setLabel] = useState("");
  const [targetProjectId, setTargetProjectId] = useState(`${projectId}-restored`);
  const [overwrite, setOverwrite] = useState(false);
  const [restoreLedger, setRestoreLedger] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await listProjectBackups(projectId);
      setBackups(response.backups);
      setSelectedId((current) => current && response.backups.some((item) => item.backup_id === current) ? current : response.backups[0]?.backup_id || null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目备份加载失败");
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
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const backup = await createProjectBackup(projectId, {
        label: label.trim() || "手动项目备份",
        include_media: includeMedia,
        include_task_ledger: includeLedger,
      });
      setLabel("");
      setSelectedId(backup.backup_id);
      setMessage(includeMedia ? "已创建包含媒体字节的校验备份。" : "已创建元数据备份；媒体文件未复制。 ");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目备份创建失败");
    } finally {
      setBusy(false);
    }
  };

  const download = async (backup: ProjectBackupSummary) => {
    setBusy(true);
    setError(null);
    try {
      const blob = await downloadProjectBackup(projectId, backup.backup_id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${backup.backup_id}.tar.gz`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目备份下载失败");
    } finally {
      setBusy(false);
    }
  };

  const restore = async () => {
    const target = targetProjectId.trim();
    if (!selectedId || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(target)) {
      setError("请输入合法的目标项目 ID（字母、数字、_、-）。");
      return;
    }
    if (!window.confirm(overwrite ? "目标目录已有内容，确认覆盖其中同名项目文件并保留额外文件吗？" : "确认恢复到这个目标项目目录吗？")) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await restoreProjectBackup(projectId, selectedId, {
        target_project_id: target,
        overwrite,
        restore_task_ledger: restoreLedger,
      });
      setMessage(`已恢复 ${result.restored_files?.length || 0} 个项目文件到 ${target}；任务已使用新的 job ID。`);
      await onRestored?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目备份恢复失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={onClose}>
      <div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-5xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-studio-border">
          <div className="flex items-center gap-2"><Archive className="w-4 h-4 text-studio-accent" /><div><h2 className="text-sm font-semibold">项目备份与恢复</h2><p className="text-[10px] text-studio-muted">{projectId} · 逐文件 SHA-256 校验 · 禁止路径穿越与凭据导出</p></div></div>
          <button onClick={onClose} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button>
        </div>
        <div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">
          {error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}
          {message && <div className="p-2 rounded bg-green-500/10 border border-green-500/20 text-xs text-green-300">{message}</div>}

          <div className="grid grid-cols-1 lg:grid-cols-[1fr_1.4fr] gap-4">
            <section className="border border-studio-border rounded-lg p-3 space-y-2.5">
              <h3 className="text-xs font-semibold flex items-center gap-1.5"><HardDrive className="w-3.5 h-3.5 text-studio-accent" />创建可恢复备份</h3>
              <input value={label} onChange={(event) => setLabel(event.target.value)} placeholder="备份名称（可选）" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent" />
              <label className="flex items-center gap-2 text-[10px] text-studio-muted"><input type="checkbox" checked={includeMedia} onChange={(event) => setIncludeMedia(event.target.checked)} />包含媒体文件字节（归档会更大）</label>
              <label className="flex items-center gap-2 text-[10px] text-studio-muted"><input type="checkbox" checked={includeLedger} onChange={(event) => setIncludeLedger(event.target.checked)} />包含任务账本快照（恢复时生成新 job ID）</label>
              <button onClick={() => void create()} disabled={busy} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-studio-accent text-white text-xs disabled:opacity-40"><Archive className="w-3 h-3" />创建备份</button>
              <p className="text-[9px] text-studio-muted">项目 JSON、脚本和工作流等结构化文件始终归档；.history、.sync、audit.json 和符号链接不进入归档。</p>
            </section>

            <section className="border border-studio-border rounded-lg p-3">
              <div className="flex items-center justify-between mb-2"><h3 className="text-xs font-semibold">已有备份</h3><button onClick={() => void load()} disabled={busy} className="inline-flex items-center gap-1 px-2 py-1 rounded border border-studio-border text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40"><RefreshCw className="w-3 h-3" />刷新</button></div>
              {loading ? <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-3.5 h-3.5 animate-spin" />加载备份…</div> : <div className="space-y-1.5 max-h-48 overflow-auto">
                {backups.map((backup) => <div key={backup.backup_id} className={`flex items-center gap-2 p-2 rounded border ${selectedId === backup.backup_id ? "border-studio-accent bg-studio-accent/10" : "border-studio-border"}`}>
                  <button onClick={() => setSelectedId(backup.backup_id)} className="min-w-0 flex-1 text-left"><div className="flex items-center justify-between gap-2"><span className="text-xs font-medium truncate">{backup.label || backup.backup_id}</span><span className="text-[9px] text-studio-muted shrink-0">{formatBytes(backup.archive_bytes)}</span></div><div className="text-[9px] text-studio-muted mt-0.5">{new Date(backup.created_at).toLocaleString()} · {backup.file_count} 文件 · {backup.media_policy === "included_as_bytes" ? "含媒体" : "仅元数据"} · 任务 {backup.task_ledger_count}</div></button>
                  <button onClick={() => void download(backup)} disabled={busy} className="p-1.5 rounded text-studio-muted hover:text-white hover:bg-studio-panelHover disabled:opacity-40" title="下载归档"><Download className="w-3.5 h-3.5" /></button>
                </div>)}
                {backups.length === 0 && <p className="text-[10px] text-studio-muted">还没有项目备份。</p>}
              </div>}
            </section>
          </div>

          <section className="border border-studio-border rounded-lg p-3 space-y-2.5">
            <h3 className="text-xs font-semibold flex items-center gap-1.5"><RotateCcw className="w-3.5 h-3.5 text-studio-accent" />恢复到新项目或指定目录</h3>
            <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_auto] gap-2 items-center">
              <input value={targetProjectId} onChange={(event) => setTargetProjectId(event.target.value.replace(/[^a-zA-Z0-9_-]/g, "-"))} placeholder="目标项目 ID" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs font-mono focus:outline-none focus:border-studio-accent" />
              <label className="flex items-center gap-2 text-[10px] text-studio-muted whitespace-nowrap"><input type="checkbox" checked={overwrite} onChange={(event) => setOverwrite(event.target.checked)} />允许覆盖同名文件</label>
              <label className="flex items-center gap-2 text-[10px] text-studio-muted whitespace-nowrap"><input type="checkbox" checked={restoreLedger} onChange={(event) => setRestoreLedger(event.target.checked)} />恢复任务账本</label>
            </div>
            <button onClick={() => void restore()} disabled={busy || !selectedId} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-amber-600/90 text-white text-xs disabled:opacity-40"><RotateCcw className="w-3 h-3" />恢复选中的备份</button>
            <div className="flex items-start gap-2 p-2 rounded border border-emerald-500/20 bg-emerald-500/5 text-[10px] text-studio-muted"><ShieldCheck className="w-3.5 h-3.5 text-emerald-400 shrink-0 mt-0.5" /><span>恢复前会验证归档 manifest、每个文件的 SHA-256 和字节数；不提取绝对路径、目录穿越、符号链接。媒体不会在界面中预览。</span></div>
          </section>
          {busy && <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-3.5 h-3.5 animate-spin" />处理中…</div>}
        </div>
      </div>
    </div>
  );
}
