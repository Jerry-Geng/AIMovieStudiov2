"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { CheckCircle2, Clock3, ExternalLink, Loader2, Pause, Play, RefreshCw, RotateCcw, Square, X } from "lucide-react";
import { controlProjectTask, fetchProjectTasks, type ProjectTask, type TaskControlAction } from "@/lib/api";
import type { WorkspaceNotify } from "@/components/shared/WorkspaceFeedback";

interface Props {
  projectId: string;
  onClose: () => void;
  onOpenSource?: (task: ProjectTask) => void;
  onNotify?: WorkspaceNotify;
}

const ACTIVE_STATUSES = new Set(["pending", "queued", "running", "processing", "paused"]);
const JOB_TYPES = [
  ["", "全部任务"],
  ["image", "图片生成"],
  ["video", "视频生成"],
  ["audio", "音频生成"],
  ["scene_queue", "场景队列"],
  ["project_queue", "项目队列"],
  ["production_node", "画布运行"],
  ["timeline_render", "时间线渲染"],
  ["export", "项目导出"],
] as const;

function statusLabel(status: string): string {
  return {
    pending: "等待中",
    queued: "排队中",
    running: "运行中",
    processing: "处理中",
    paused: "已暂停",
    succeeded: "已完成",
    success: "已完成",
    completed: "已完成",
    failed: "失败",
    cancelled: "已取消",
    canceled: "已取消",
    skipped: "已跳过",
  }[status] || status;
}

function statusStyle(status: string): string {
  if (ACTIVE_STATUSES.has(status)) return status === "paused" ? "text-amber-200" : "text-cyan-200";
  if (["succeeded", "success", "completed"].includes(status)) return "text-emerald-200";
  if (["failed", "cancelled", "canceled"].includes(status)) return "text-red-200";
  return "text-studio-muted";
}

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value || "时间未知" : parsed.toLocaleString("zh-CN", { hour12: false });
}

function timeBoundary(value: "all" | "24h" | "7d"): string | undefined {
  if (value === "all") return undefined;
  const duration = value === "24h" ? 24 * 60 * 60 * 1_000 : 7 * 24 * 60 * 60 * 1_000;
  return new Date(Date.now() - duration).toISOString();
}

function actionLabel(action: TaskControlAction): string {
  return action === "pause" ? "暂停" : action === "resume" ? "继续" : action === "retry" ? "重试" : "取消";
}

function actionIcon(action: TaskControlAction) {
  return action === "pause" ? <Pause className="h-3 w-3" />
    : action === "resume" ? <Play className="h-3 w-3" />
      : action === "retry" ? <RotateCcw className="h-3 w-3" />
        : <Square className="h-3 w-3" />;
}

export function TaskCenterPanel({ projectId, onClose, onOpenSource, onNotify }: Props) {
  const [tasks, setTasks] = useState<ProjectTask[]>([]);
  const [activeCount, setActiveCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [jobType, setJobType] = useState("");
  const [sceneId, setSceneId] = useState("");
  const [shotId, setShotId] = useState("");
  const [timeWindow, setTimeWindow] = useState<"all" | "24h" | "7d">("all");
  const [busyTaskId, setBusyTaskId] = useState<string | null>(null);

  const refresh = useCallback(async (background = false) => {
    try {
      if (background) setRefreshing(true);
      else setLoading(true);
      const response = await fetchProjectTasks(projectId, {
        jobType: jobType || undefined,
        sceneId: sceneId.trim() || undefined,
        shotId: shotId.trim() || undefined,
        updatedAfter: timeBoundary(timeWindow),
      });
      setTasks(response.tasks);
      setActiveCount(response.active_count);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务列表加载失败");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [jobType, projectId, sceneId, shotId, timeWindow]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { void refresh(true); }, activeCount ? 2_500 : 8_000);
    return () => window.clearInterval(timer);
  }, [activeCount, refresh]);

  const visibleTasks = useMemo(() => tasks.filter((task) => {
    if (statusFilter === "active") return ACTIVE_STATUSES.has(task.status);
    return statusFilter === "all" || task.status === statusFilter;
  }), [statusFilter, tasks]);

  const runAction = async (task: ProjectTask, action: TaskControlAction) => {
    if (busyTaskId) return;
    if ((action === "cancel" || action === "retry") && !window.confirm(`确认${actionLabel(action)}任务“${task.label}”？`)) return;
    try {
      setBusyTaskId(task.task_id);
      setError("");
      await controlProjectTask(projectId, task, action);
      onNotify?.(`${task.label}：已${actionLabel(action)}`, "success");
      await refresh(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `${actionLabel(action)}任务失败`);
    } finally {
      setBusyTaskId(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm">
      <section className="flex h-full max-h-[900px] w-full max-w-[1250px] min-w-0 flex-col overflow-hidden rounded-2xl border border-studio-border bg-studio-bg shadow-2xl">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-studio-border bg-studio-panel/80 px-4">
          <Clock3 className="h-4 w-4 text-cyan-300" />
          <div>
            <h2 className="text-sm font-semibold text-studio-text">统一任务中心</h2>
            <p className="text-[10px] text-studio-muted">状态来自项目 job ledger；刷新或服务重启后仍可恢复</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <span className="rounded-full border border-cyan-400/20 bg-cyan-950/20 px-2 py-1 text-[9px] text-cyan-100">{activeCount} 个活动任务</span>
            <button type="button" onClick={() => void refresh(true)} disabled={refreshing} className="rounded p-1.5 text-studio-muted hover:bg-white/10 hover:text-studio-text disabled:opacity-40" title="刷新任务">
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            </button>
            <button type="button" onClick={onClose} className="rounded p-1.5 text-studio-muted hover:bg-white/10 hover:text-studio-text" title="关闭任务中心"><X className="h-4 w-4" /></button>
          </div>
        </header>

        {error && <div className="shrink-0 border-b border-red-400/20 bg-red-950/30 px-4 py-2 text-[10px] text-red-200">{error}</div>}

        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-studio-border bg-studio-panel/35 px-4 py-3">
          <select value={jobType} onChange={(event) => setJobType(event.target.value)} className="h-8 rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none focus:border-cyan-400">
            {JOB_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)} className="h-8 rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none focus:border-cyan-400">
            <option value="all">全部状态</option><option value="active">活动任务</option><option value="queued">排队中</option><option value="running">运行中</option><option value="paused">已暂停</option><option value="succeeded">已完成</option><option value="failed">失败</option>
          </select>
          <input value={sceneId} onChange={(event) => setSceneId(event.target.value)} placeholder="场景 ID" className="h-8 w-36 rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none focus:border-cyan-400" />
          <input value={shotId} onChange={(event) => setShotId(event.target.value)} placeholder="镜头 ID" className="h-8 w-36 rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none focus:border-cyan-400" />
          <select value={timeWindow} onChange={(event) => setTimeWindow(event.target.value as typeof timeWindow)} className="h-8 rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none focus:border-cyan-400">
            <option value="all">全部时间</option><option value="24h">最近 24 小时</option><option value="7d">最近 7 天</option>
          </select>
          <span className="ml-auto text-[10px] text-studio-muted">显示 {visibleTasks.length}/{tasks.length}</span>
        </div>

        <div className="flex-1 overflow-y-auto p-4">
          {loading ? <div className="flex justify-center p-12"><Loader2 className="h-5 w-5 animate-spin text-cyan-300" /></div>
            : visibleTasks.length === 0 ? <div className="rounded-xl border border-dashed border-studio-border p-12 text-center text-xs text-studio-muted">没有符合筛选条件的任务。</div>
              : <div className="space-y-2">
                {visibleTasks.map((task) => (
                  <article key={task.task_id} className="rounded-xl border border-studio-border bg-studio-panel/45 p-3">
                    <div className="flex flex-wrap items-start gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <h3 className="truncate text-xs font-semibold text-studio-text">{task.label}</h3>
                          <span className="rounded bg-studio-bg/70 px-1.5 py-0.5 text-[9px] text-studio-muted">{task.job_type}</span>
                          <span className={`text-[10px] ${statusStyle(task.status)}`}>{statusLabel(task.status)}</span>
                        </div>
                        <p className="mt-1 truncate font-mono text-[9px] text-studio-muted" title={task.task_id}>{task.task_id}</p>
                      </div>
                      <div className="text-right text-[9px] text-studio-muted">更新 {formatTime(task.updated_at)}<br />{task.model_id ? `模型 ${task.model_id}` : "本地任务"}</div>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[9px] text-studio-muted">
                      {task.progress !== null && <span className="inline-flex items-center gap-1"><span className="h-1.5 w-24 overflow-hidden rounded bg-studio-bg"><span className="block h-full bg-cyan-400" style={{ width: `${task.progress}%` }} /></span>{task.progress}%</span>}
                      {task.scene_id && <span>场景：{task.scene_id}</span>}
                      {task.shot_id && <span>镜头：{task.shot_id}</span>}
                      <span>来源：{task.source.stage}{task.source.node_id ? ` · 节点 ${task.source.node_id}` : ""}</span>
                    </div>
                    {task.error && <details className="mt-2 rounded border border-red-400/20 bg-red-950/15 px-2 py-1.5"><summary className="cursor-pointer text-[9px] text-red-200">查看脱敏错误</summary><p className="mt-1 whitespace-pre-wrap text-[9px] leading-4 text-red-200/80">{task.error}</p></details>}
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <button type="button" onClick={() => onOpenSource?.(task)} className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[9px] text-studio-muted hover:border-cyan-400/50 hover:text-cyan-100"><ExternalLink className="h-3 w-3" />打开来源</button>
                      {task.actions.map((action) => <button key={action} type="button" disabled={busyTaskId === task.task_id} onClick={() => void runAction(task, action)} className={`flex items-center gap-1 rounded-md px-2 py-1 text-[9px] disabled:opacity-40 ${action === "cancel" ? "border border-red-400/30 text-red-200 hover:bg-red-500/15" : "bg-cyan-500/15 text-cyan-100 hover:bg-cyan-500/25"}`}>{busyTaskId === task.task_id ? <Loader2 className="h-3 w-3 animate-spin" /> : actionIcon(action)}{actionLabel(action)}</button>)}
                      {!task.actions.length && <span className="inline-flex items-center gap-1 text-[9px] text-studio-muted"><CheckCircle2 className="h-3 w-3 text-emerald-300" />当前任务没有可用控制动作</span>}
                    </div>
                  </article>
                ))}
              </div>}
        </div>
      </section>
    </div>
  );
}
