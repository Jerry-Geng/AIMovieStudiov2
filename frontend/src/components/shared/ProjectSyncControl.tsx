"use client";

import { useEffect, useMemo, useState } from "react";
import {
  deleteProjectSyncSession,
  getProjectSyncState,
  heartbeatProjectSyncSession,
  registerProjectSyncSession,
  type ProjectSyncSession,
  type ProjectSyncState,
} from "@/lib/api";
import { CheckCircle2, Loader2, MonitorSmartphone, RefreshCw, Users, X } from "lucide-react";

interface ProjectSyncControlProps {
  projectId: string;
  onRefresh: () => Promise<void>;
}

function localClientId() {
  if (typeof window === "undefined") return "server-rendered-client";
  const key = "aims2_project_sync_client_id";
  const existing = window.localStorage.getItem(key);
  if (existing) return existing;
  const value = `browser-${typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2)}`;
  window.localStorage.setItem(key, value);
  return value;
}

function deviceName() {
  if (typeof navigator === "undefined") return "LAN browser";
  const mobile = /Android|iPhone|iPad|Mobile/i.test(navigator.userAgent);
  return mobile ? "Mobile browser" : "Desktop browser";
}

function shortHash(value: string) {
  return value ? `${value.slice(0, 12)}…` : "—";
}

export function ProjectSyncControl({ projectId, onRefresh }: ProjectSyncControlProps) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<ProjectSyncState | null>(null);
  const [session, setSession] = useState<ProjectSyncSession | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const clientId = useMemo(localClientId, []);

  useEffect(() => {
    let disposed = false;
    let activeSession: ProjectSyncSession | null = null;
    let interval: ReturnType<typeof setInterval> | null = null;
    const poll = async () => {
      try {
        const response = activeSession
          ? await heartbeatProjectSyncSession(projectId, activeSession.session_id)
          : await getProjectSyncState(projectId);
        if (disposed) return;
        if ("session" in response) {
          activeSession = response.session;
          setSession(response.session);
          setState(response.state);
        } else {
          setState(response);
        }
        setError(null);
      } catch (err) {
        if (!disposed) setError(err instanceof Error ? err.message : "项目同步状态加载失败");
      } finally {
        if (!disposed) setLoading(false);
      }
    };
    const start = async () => {
      try {
        const response = await registerProjectSyncSession(projectId, {
          client_id: clientId,
          device_name: deviceName(),
          platform: typeof navigator !== "undefined" ? navigator.userAgent.slice(0, 96) : "browser",
        });
        if (disposed) return;
        activeSession = response.session;
        setSession(response.session);
        setState(response.state);
        setLoading(false);
        interval = setInterval(() => void poll(), 15000);
      } catch (err) {
        if (!disposed) {
          setError(err instanceof Error ? err.message : "项目同步会话建立失败");
          setLoading(false);
        }
      }
    };
    void start();
    return () => {
      disposed = true;
      if (interval) clearInterval(interval);
      if (activeSession) void deleteProjectSyncSession(projectId, activeSession.session_id).catch(() => undefined);
    };
  }, [clientId, projectId]);

  const refreshState = async () => {
    setBusy(true);
    setError(null);
    try {
      await onRefresh();
      const response = session ? await heartbeatProjectSyncSession(projectId, session.session_id) : await getProjectSyncState(projectId);
      if ("session" in response) setSession(response.session);
      setState("state" in response ? response.state : response);
      setMessage("项目数据已按当前服务器版本刷新");
    } catch (err) {
      setError(err instanceof Error ? err.message : "项目数据刷新失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button onClick={() => setOpen(true)} className="relative flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-studio-muted hover:text-studio-text hover:bg-studio-panelHover transition-colors" title="LAN multi-client project sync">
        <MonitorSmartphone className="w-4 h-4" />
        {state && state.sessions.length > 1 && <span className="absolute -top-1 -right-1 min-w-3.5 h-3.5 px-0.5 rounded-full bg-studio-accent text-[8px] text-white flex items-center justify-center">{state.sessions.length}</span>}
      </button>
      {open && <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={() => setOpen(false)}><div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-3xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}><div className="flex items-center justify-between px-5 py-3 border-b border-studio-border"><div className="flex items-center gap-2"><MonitorSmartphone className="w-4 h-4 text-studio-accent" /><div><h2 className="text-sm font-semibold">跨端项目同步</h2><p className="text-[10px] text-studio-muted">局域网浏览器/受控客户端 · {projectId}</p></div></div><button onClick={() => setOpen(false)} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button></div><div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">{error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}{message && <div className="p-2 rounded bg-green-500/10 border border-green-500/20 text-xs text-green-300">{message}</div>}{loading ? <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-4 h-4 animate-spin" />连接项目同步服务…</div> : state ? <><div className="grid grid-cols-2 md:grid-cols-4 gap-2"><div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted">项目版本</div><div className="text-xs font-mono mt-1">{shortHash(state.project_state_hash)}</div><div className="text-[9px] text-studio-muted mt-1">{state.metadata_file_count} 个元数据文件</div></div><div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted">同步状态</div><div className="text-xs font-semibold mt-1 flex items-center gap-1 text-green-400"><CheckCircle2 className="w-3 h-3" />已连接</div><div className="text-[9px] text-studio-muted mt-1">总状态 {shortHash(state.state_hash)}</div></div><div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted">活动任务</div><div className="text-lg font-semibold mt-1">{state.active_tasks.length}</div><div className="text-[9px] text-studio-muted mt-1">其他客户端可见</div></div><div className="border border-studio-border rounded-lg p-3"><div className="text-[10px] text-studio-muted">在线客户端</div><div className="text-lg font-semibold mt-1">{state.sessions.length}</div><div className="text-[9px] text-studio-muted mt-1">含当前会话</div></div></div><div className="flex items-center justify-between"><h3 className="text-xs font-semibold flex items-center gap-1.5"><Users className="w-3.5 h-3.5 text-studio-accent" />在线客户端</h3><button onClick={() => void refreshState()} disabled={busy} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-studio-accent text-white text-xs disabled:opacity-40"><RefreshCw className={`w-3 h-3 ${busy ? "animate-spin" : ""}`} />刷新项目数据</button></div><div className="space-y-1.5">{state.sessions.map((item) => <div key={item.session_id} className="flex items-center justify-between gap-2 p-2 rounded border border-studio-border text-[10px]"><span className="truncate">{item.device_name} · {item.platform}</span><span className="text-studio-muted shrink-0">{item.actor.username} · {new Date(item.last_seen_at).toLocaleTimeString()}</span></div>)}</div><div className="border border-studio-border rounded-lg p-3"><h3 className="text-xs font-semibold mb-2">最近任务状态</h3><div className="max-h-40 overflow-auto space-y-1">{state.recent_tasks.map((task) => <div key={task.task_id} className="flex items-center justify-between gap-2 text-[10px] border-b border-studio-border/50 pb-1 last:border-0"><span className="truncate">{task.job_type} · {task.model_id || "—"} · {task.shot_id || task.scene_id || "项目任务"}</span><span className="text-studio-muted shrink-0">{task.status}{typeof task.progress === "number" ? ` · ${Math.round(task.progress * 100)}%` : ""}</span></div>)}{!state.recent_tasks.length && <p className="text-[10px] text-studio-muted">暂无任务。</p>}</div></div><p className="text-[9px] text-studio-muted">状态由服务器项目 JSON 元数据和任务账本计算；媒体文件不在同步接口中复制或解码。当前会话：{session?.device_name || "未注册"}</p></> : <p className="text-xs text-studio-muted">暂无同步状态。</p>}</div></div></div>}
    </>
  );
}
