"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, BookOpen, Bot, Loader2, Plus, Send, X } from "lucide-react";
import {
  createCreationSession,
  fetchCreationConfig,
  fetchCreationSessions,
  fetchSourceTexts,
  sendCreationMessage,
  type CreationConfig,
  type CreationSession,
  type SourceTextRecord,
} from "@/lib/api";

type Notify = (message: string, kind?: "success" | "info" | "error") => void;

interface CreationWorkspacePanelProps {
  projectId: string;
  onClose: () => void;
  onNotify?: Notify;
}

function upsertSession(sessions: CreationSession[], next: CreationSession): CreationSession[] {
  const remaining = sessions.filter((session) => session.session_id !== next.session_id);
  return [next, ...remaining].sort((left, right) => right.updated_at.localeCompare(left.updated_at));
}

export function CreationWorkspacePanel({ projectId, onClose, onNotify }: CreationWorkspacePanelProps) {
  const [sessions, setSessions] = useState<CreationSession[]>([]);
  const [sources, setSources] = useState<SourceTextRecord[]>([]);
  const [config, setConfig] = useState<CreationConfig | null>(null);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [sourceId, setSourceId] = useState("");
  const [chapterId, setChapterId] = useState("");
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const currentSession = useMemo(
    () => sessions.find((session) => session.session_id === currentSessionId) ?? null,
    [currentSessionId, sessions],
  );
  const selectedSource = useMemo(
    () => sources.find((source) => source.source_id === sourceId) ?? null,
    [sourceId, sources],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sessionResponse, sourceResponse, configResponse] = await Promise.all([
        fetchCreationSessions(projectId),
        fetchSourceTexts(projectId),
        fetchCreationConfig(projectId),
      ]);
      setSessions(sessionResponse.sessions);
      setSources(sourceResponse.sources);
      setConfig(configResponse.llm);
      const firstSession = sessionResponse.sessions[0];
      if (firstSession) {
        setCurrentSessionId(firstSession.session_id);
        setSourceId(firstSession.source_id ?? sourceResponse.sources[0]?.source_id ?? "");
        setChapterId(firstSession.chapter_id ?? "");
      } else {
        setSourceId(sourceResponse.sources[0]?.source_id ?? "");
      }
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法加载对话创作工作区";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setLoading(false);
    }
  }, [onNotify, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const startSession = async () => {
    setBusy(true);
    setError(null);
    try {
      const response = await createCreationSession(projectId, {
        title: "新建创作对话",
        source_id: sourceId || undefined,
        chapter_id: chapterId || undefined,
      });
      setSessions((current) => upsertSession(current, response.session));
      setCurrentSessionId(response.session.session_id);
      onNotify?.("已创建创作对话", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法创建创作对话";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setBusy(false);
    }
  };

  const selectSession = (session: CreationSession) => {
    setCurrentSessionId(session.session_id);
    setSourceId(session.source_id ?? "");
    setChapterId(session.chapter_id ?? "");
    setError(null);
  };

  const send = async () => {
    const content = draft.trim();
    if (!content || busy) return;
    setBusy(true);
    setError(null);
    try {
      let session = currentSession;
      if (!session) {
        const created = await createCreationSession(projectId, {
          title: content.slice(0, 40),
          source_id: sourceId || undefined,
          chapter_id: chapterId || undefined,
        });
        session = created.session;
        setCurrentSessionId(session.session_id);
        setSessions((current) => upsertSession(current, session!));
      }
      const response = await sendCreationMessage(projectId, session.session_id, {
        content,
        source_id: sourceId || undefined,
        chapter_id: chapterId || undefined,
        context_chars: 12000,
      });
      setSessions((current) => upsertSession(current, response.session));
      setDraft("");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "创作模型调用失败";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-3 sm:p-6" role="dialog" aria-modal="true" aria-label="对话创作">
      <div className="flex h-[min(88vh,820px)] w-full max-w-7xl flex-col overflow-hidden rounded-2xl border border-studio-border bg-studio-bg shadow-2xl">
        <header className="flex items-center justify-between border-b border-studio-border px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-3"><div className="rounded-xl bg-violet-400/15 p-2 text-violet-300"><Bot className="h-5 w-5" /></div><div className="min-w-0"><h2 className="truncate text-sm font-semibold text-studio-text">对话创作</h2><p className="truncate text-[11px] text-studio-muted">原文上下文 → 对话讨论 → 可审阅改编草稿</p></div></div>
          <div className="flex items-center gap-2"><span className={`hidden rounded-full border px-2 py-1 text-[10px] sm:inline ${config?.configured ? "border-emerald-400/30 text-emerald-300" : "border-amber-400/30 text-amber-300"}`}>{config ? `${config.provider} · ${config.model}` : "读取模型配置…"}</span><button type="button" onClick={onClose} className="rounded-lg p-2 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" aria-label="关闭对话创作"><X className="h-4 w-4" /></button></div>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <aside className="flex w-full shrink-0 flex-col border-b border-studio-border lg:w-72 lg:border-b-0 lg:border-r">
            <div className="flex items-center justify-between border-b border-studio-border p-3"><span className="text-xs font-medium text-studio-text">对话</span><button type="button" disabled={busy} onClick={() => void startSession()} className="flex items-center gap-1 rounded-lg border border-studio-border px-2 py-1.5 text-[11px] text-studio-muted hover:bg-studio-panelHover hover:text-studio-text disabled:opacity-50"><Plus className="h-3.5 w-3.5" />新建</button></div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2">
              {loading ? <div className="flex items-center justify-center gap-2 py-10 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />加载中…</div> : sessions.length === 0 ? <div className="px-3 py-10 text-center text-xs leading-6 text-studio-muted">还没有对话。<br />选择原文后点击“新建”。</div> : <div className="space-y-1">{sessions.map((session) => <button key={session.session_id} type="button" onClick={() => selectSession(session)} className={`w-full rounded-xl border p-3 text-left ${currentSessionId === session.session_id ? "border-violet-300/50 bg-violet-300/10" : "border-transparent hover:bg-studio-panelHover"}`}><div className="truncate text-xs font-medium text-studio-text">{session.title}</div><div className="mt-1 text-[10px] text-studio-muted">{session.messages.length} 条消息</div></button>)}</div>}
            </div>
          </aside>

          <main className="flex min-h-0 flex-1 flex-col">
            <div className="flex flex-wrap items-center gap-2 border-b border-studio-border px-4 py-3 sm:px-5"><BookOpen className="h-4 w-4 shrink-0 text-studio-accent" /><select value={sourceId} onChange={(event) => { setSourceId(event.target.value); setChapterId(""); }} className="min-w-0 flex-1 rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text outline-none focus:border-studio-accent"><option value="">不使用原文上下文</option>{sources.map((source) => <option key={source.source_id} value={source.source_id}>{source.title}</option>)}</select><select value={chapterId} disabled={!selectedSource} onChange={(event) => setChapterId(event.target.value)} className="max-w-[40%] rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text outline-none disabled:opacity-50"><option value="">全文</option>{selectedSource?.chapters.map((chapter) => <option key={chapter.chapter_id} value={chapter.chapter_id}>{chapter.title}</option>)}</select></div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-6">
              {!currentSession ? <div className="flex h-full items-center justify-center text-center text-xs leading-6 text-studio-muted">先选择原文上下文，然后点击“新建”<br />或者直接在下方发送第一条消息。</div> : currentSession.messages.length === 0 ? <div className="flex h-full items-center justify-center text-center text-xs leading-6 text-studio-muted">这是一个空白创作对话。<br />可以问：概括这一章、分析人物动机、设计分场或改写成影视对白。</div> : currentSession.messages.map((message) => <div key={message.message_id} className={`flex ${message.role === "user" ? "justify-end" : "justify-start"}`}><div className={`max-w-[90%] rounded-2xl px-4 py-3 text-xs leading-6 ${message.role === "user" ? "bg-studio-accent text-white" : "border border-studio-border bg-studio-panel text-studio-text"}`}><div className="whitespace-pre-wrap">{message.content}</div>{message.role === "assistant" && message.provider && <div className="mt-2 text-[10px] text-studio-muted">{message.provider} · {message.model}</div>}</div></div>)}
            </div>
            {error && <div className="flex items-start gap-2 border-t border-amber-400/20 bg-amber-400/5 px-4 py-2 text-xs text-amber-200 sm:px-5"><AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</div>}
            {!config?.configured && !loading && <div className="border-t border-amber-400/20 bg-amber-400/5 px-4 py-2 text-[11px] text-amber-200 sm:px-5">模型尚未配置：默认会尝试本机 Ollama 的 <code>qwen3:8b</code>；请在服务环境中配置 `CREATION_LLM_BASE_URL` 和 `CREATION_LLM_MODEL`，或切换到 Dify provider。</div>}
            <div className="border-t border-studio-border p-3 sm:p-4"><div className="flex items-end gap-2 rounded-xl border border-studio-border bg-studio-panel p-2 focus-within:border-studio-accent"><textarea value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); void send(); } }} placeholder="和创作助手讨论原文、人物、结构或改编方向…（Ctrl/Cmd+Enter 发送）" rows={3} className="min-h-[72px] flex-1 resize-none bg-transparent px-2 py-1 text-xs leading-6 text-studio-text outline-none placeholder:text-studio-muted" /><button type="button" disabled={busy || !draft.trim()} onClick={() => void send()} className="rounded-lg bg-violet-500 p-2.5 text-white hover:bg-violet-400 disabled:cursor-not-allowed disabled:opacity-50" aria-label="发送消息">{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}</button></div></div>
          </main>
        </div>
      </div>
    </div>
  );
}
