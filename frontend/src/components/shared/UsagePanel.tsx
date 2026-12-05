"use client";

import { useEffect, useState } from "react";
import { fetchProjectUsage, type ProjectUsageResponse, type UsageMetric } from "@/lib/api";
import { BarChart3, Clock3, Cpu, DollarSign, HardDrive, Loader2, Users, X } from "lucide-react";

interface UsagePanelProps {
  projectId: string;
  onClose: () => void;
}

function seconds(value: number | null | undefined) {
  if (!value) return "0s";
  if (value < 60) return `${value.toFixed(1)}s`;
  return `${(value / 60).toFixed(1)}m`;
}

function bytes(value: number | undefined) {
  if (!value) return "0 B";
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function metricValue(metric: UsageMetric, field: keyof UsageMetric) {
  const value = metric[field];
  return typeof value === "number" ? value : 0;
}

function MetricTable({ title, rows }: { title: string; rows: Array<UsageMetric & { id: string; label: string }> }) {
  return (
    <section className="border border-studio-border rounded-lg p-3 min-w-0">
      <div className="flex items-center justify-between mb-2"><h3 className="text-xs font-semibold">{title}</h3><span className="text-[10px] text-studio-muted">{rows.length} 项</span></div>
      <div className="max-h-44 overflow-auto space-y-1.5">
        {rows.map((row) => <div key={row.id} className="flex items-center justify-between gap-2 text-[10px] border-b border-studio-border/50 pb-1.5 last:border-0"><span className="truncate" title={row.label}>{row.label}</span><span className="text-studio-muted shrink-0">{row.jobs} 任务 · {seconds(row.actual_wall_seconds || row.estimated_wall_seconds)} · {row.failed ? `${row.failed} 失败` : "完成"}</span></div>)}
        {!rows.length && <p className="text-[10px] text-studio-muted">暂无记录。</p>}
      </div>
    </section>
  );
}

export function UsagePanel({ projectId, onClose }: UsagePanelProps) {
  const [usage, setUsage] = useState<ProjectUsageResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    void fetchProjectUsage(projectId, { taskLimit: 200, includeStorage: true }).then((value) => {
      if (active) setUsage(value);
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : "使用量统计加载失败");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [projectId]);

  const totals = usage?.totals;
  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={onClose}>
      <div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-6xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-studio-border"><div className="flex items-center gap-2"><BarChart3 className="w-4 h-4 text-studio-accent" /><div><h2 className="text-sm font-semibold">使用量与成本</h2><p className="text-[10px] text-studio-muted">{projectId} · 任务账本和项目文件元数据 · 不读取媒体内容</p></div></div><button onClick={onClose} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button></div>
        <div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">
          {error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}
          {loading ? <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-4 h-4 animate-spin" />加载统计…</div> : usage && totals ? <>
            <div className="grid grid-cols-2 lg:grid-cols-5 gap-2">
              <div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted flex items-center gap-1"><BarChart3 className="w-3 h-3" />任务</div><div className="text-lg font-semibold mt-1">{totals.jobs}</div><div className="text-[9px] text-studio-muted">完成 {totals.completed} · 失败 {totals.failed}</div></div>
              <div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted flex items-center gap-1"><Clock3 className="w-3 h-3" />耗时</div><div className="text-lg font-semibold mt-1">{seconds(totals.actual_wall_seconds || totals.estimated_wall_seconds)}</div><div className="text-[9px] text-studio-muted">实际优先，估算回退</div></div>
              <div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted flex items-center gap-1"><Cpu className="w-3 h-3" />计算</div><div className="text-lg font-semibold mt-1">{seconds(totals.actual_compute_seconds || totals.estimated_compute_seconds)}</div><div className="text-[9px] text-studio-muted">GPU/Provider 计算秒</div></div>
              <div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted flex items-center gap-1"><DollarSign className="w-3 h-3" />成本</div><div className="text-lg font-semibold mt-1">{totals.actual_cost || totals.estimated_cost ? (totals.actual_cost || totals.estimated_cost).toFixed(2) : "—"}</div><div className="text-[9px] text-studio-muted">未配置价格不虚构</div></div>
              <div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted flex items-center gap-1"><HardDrive className="w-3 h-3" />文件</div><div className="text-lg font-semibold mt-1">{bytes(usage.storage?.bytes)}</div><div className="text-[9px] text-studio-muted">{usage.storage?.files || 0} 个文件</div></div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4"><MetricTable title="按模型" rows={usage.by_model} /><MetricTable title="按用户" rows={usage.by_user} /><MetricTable title="按场景" rows={usage.by_scene} /><MetricTable title="按镜头" rows={usage.by_shot} /></div>

            <section className="border border-studio-border rounded-lg p-3"><div className="flex items-center justify-between mb-2"><h3 className="text-xs font-semibold flex items-center gap-1.5"><Users className="w-3.5 h-3.5 text-studio-accent" />任务明细</h3><span className="text-[10px] text-studio-muted">显示 {usage.tasks.length} / {usage.task_count}</span></div><div className="max-h-56 overflow-auto border border-studio-border rounded"><table className="w-full text-[10px]"><thead className="sticky top-0 bg-studio-panel border-b border-studio-border"><tr><th className="text-left px-2 py-1.5">任务</th><th className="text-left px-2 py-1.5">模型</th><th className="text-left px-2 py-1.5">用户</th><th className="text-left px-2 py-1.5">场景 / 镜头</th><th className="text-left px-2 py-1.5">状态</th><th className="text-left px-2 py-1.5">耗时</th></tr></thead><tbody>{usage.tasks.map((task) => <tr key={task.task_id} className="border-b border-studio-border/50 last:border-0"><td className="px-2 py-1.5">{task.job_type}</td><td className="px-2 py-1.5">{task.model_id}</td><td className="px-2 py-1.5">{task.user.username}</td><td className="px-2 py-1.5">{task.scene_name} / {task.shot_id || "—"}</td><td className={`px-2 py-1.5 ${task.status.toLowerCase() === "failed" ? "text-red-300" : "text-studio-muted"}`}>{task.status}</td><td className="px-2 py-1.5">{seconds(task.actual_wall_seconds || task.estimated_wall_seconds)}</td></tr>)}</tbody></table></div></section>
          </> : <p className="text-xs text-studio-muted">暂无统计数据。</p>}
        </div>
      </div>
    </div>
  );
}
