"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, BookOpen, Bot, Loader2, Plus, Send, X } from "lucide-react";
import {
  approveScreenplayDraft,
  applyScreenplayDraft,
  createScreenplayDraft,
  createCreationSession,
  fetchCreationConfig,
  fetchCreationDrafts,
  fetchCreationSessions,
  fetchSourceTexts,
  regenerateScreenplayScene,
  sendCreationMessage,
  undoScreenplayApplication,
  type CreationConfig,
  type CreationSession,
  type ScreenplayDraft,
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
  const [drafts, setDrafts] = useState<ScreenplayDraft[]>([]);
  const [selectedDraftId, setSelectedDraftId] = useState<string | null>(null);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [sourceId, setSourceId] = useState("");
  const [chapterId, setChapterId] = useState("");
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [draftBusy, setDraftBusy] = useState(false);
  const [regeneratingScene, setRegeneratingScene] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const currentSession = useMemo(
    () => sessions.find((session) => session.session_id === currentSessionId) ?? null,
    [currentSessionId, sessions],
  );
  const selectedSource = useMemo(
    () => sources.find((source) => source.source_id === sourceId) ?? null,
    [sourceId, sources],
  );
  const currentDraft = useMemo(
    () => drafts.find((draft) => draft.draft_id === selectedDraftId) ?? null,
    [drafts, selectedDraftId],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sessionResponse, sourceResponse, configResponse, draftResponse] = await Promise.all([
        fetchCreationSessions(projectId),
        fetchSourceTexts(projectId),
        fetchCreationConfig(projectId),
        fetchCreationDrafts(projectId),
      ]);
      setSessions(sessionResponse.sessions);
      setSources(sourceResponse.sources);
      setConfig(configResponse.llm);
      setDrafts(draftResponse.drafts);
      setSelectedDraftId(draftResponse.drafts[0]?.draft_id ?? null);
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
    const latestDraft = drafts.find((draft) => draft.session_id === session.session_id);
    setSelectedDraftId(latestDraft?.draft_id ?? null);
  };

  const generateDraft = async () => {
    if (!currentSession || !sourceId || draftBusy || busy) return;
    setDraftBusy(true);
    setError(null);
    try {
      const response = await createScreenplayDraft(projectId, currentSession.session_id, {
        source_id: sourceId,
        chapter_id: chapterId || undefined,
        scene_count: 3,
        shots_per_scene: 4,
        context_chars: 12000,
      });
      setDrafts((current) => [response.draft, ...current.filter((draft) => draft.draft_id !== response.draft.draft_id)]);
      setSelectedDraftId(response.draft.draft_id);
      onNotify?.("剧本草稿已生成，当前仍处于待审核状态", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法生成剧本草稿";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setDraftBusy(false);
    }
  };

  const regenerateScene = async (sceneNumber: number) => {
    if (!currentDraft || !sourceId || regeneratingScene !== null) return;
    const instruction = window.prompt("本场重生成要求（可留空使用默认要求）", "只重新设计这一场，保留与前后场景的连续性。");
    if (instruction === null) return;
    setRegeneratingScene(sceneNumber);
    setError(null);
    try {
      const response = await regenerateScreenplayScene(projectId, currentDraft.draft_id, sceneNumber, {
        source_id: sourceId,
        chapter_id: chapterId || undefined,
        instruction: instruction.trim() || undefined,
        shots_per_scene: 4,
        context_chars: 12000,
      });
      setDrafts((current) => [response.draft, ...current.filter((draft) => draft.draft_id !== response.draft.draft_id)]);
      setSelectedDraftId(response.draft.draft_id);
      onNotify?.(`第 ${sceneNumber} 场已生成新版本`, "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法重新生成场景";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setRegeneratingScene(null);
    }
  };

  const decideDraft = async (action: "approve" | "apply") => {
    if (!currentDraft || draftBusy) return;
    setDraftBusy(true);
    setError(null);
    try {
      const response = action === "approve"
        ? await approveScreenplayDraft(projectId, currentDraft.draft_id, currentDraft.revision)
        : await applyScreenplayDraft(projectId, currentDraft.draft_id, undefined, currentDraft.revision);
      setDrafts((current) => [response.draft, ...current.filter((draft) => draft.draft_id !== response.draft.draft_id)]);
      setSelectedDraftId(response.draft.draft_id);
      onNotify?.(action === "approve" ? "剧本草稿已批准，可应用到生产链路" : "已将草稿场景追加到项目，未启动生成", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法更新剧本草稿状态";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setDraftBusy(false);
    }
  };

  const undoApplication = async (applicationId: string) => {
    if (!currentDraft || draftBusy) return;
    setDraftBusy(true);
    setError(null);
    try {
      const response = await undoScreenplayApplication(projectId, currentDraft.draft_id, applicationId);
      setDrafts((current) => [response.draft, ...current.filter((draft) => draft.draft_id !== response.draft.draft_id)]);
      setSelectedDraftId(response.draft.draft_id);
      onNotify?.("已撤销该草稿应用的场景壳，不影响其他旧场景", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法撤销剧本应用";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setDraftBusy(false);
    }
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
          <div className="flex items-center gap-2"><span className={`hidden rounded-full border px-2 py-1 text-[10px] sm:inline ${config?.available ? "border-emerald-400/30 text-emerald-300" : "border-amber-400/30 text-amber-300"}`}>{config ? `${config.provider} · ${config.model} · ${config.available ? "可达" : config.status}` : "读取模型配置…"}</span><button type="button" onClick={onClose} className="rounded-lg p-2 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" aria-label="关闭对话创作"><X className="h-4 w-4" /></button></div>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <aside className="flex w-full shrink-0 flex-col border-b border-studio-border lg:w-72 lg:border-b-0 lg:border-r">
            <div className="flex items-center justify-between border-b border-studio-border p-3"><span className="text-xs font-medium text-studio-text">对话</span><button type="button" disabled={busy} onClick={() => void startSession()} className="flex items-center gap-1 rounded-lg border border-studio-border px-2 py-1.5 text-[11px] text-studio-muted hover:bg-studio-panelHover hover:text-studio-text disabled:opacity-50"><Plus className="h-3.5 w-3.5" />新建</button></div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2">
              {loading ? <div className="flex items-center justify-center gap-2 py-10 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />加载中…</div> : sessions.length === 0 ? <div className="px-3 py-10 text-center text-xs leading-6 text-studio-muted">还没有对话。<br />选择原文后点击“新建”。</div> : <div className="space-y-1">{sessions.map((session) => <button key={session.session_id} type="button" onClick={() => selectSession(session)} className={`w-full rounded-xl border p-3 text-left ${currentSessionId === session.session_id ? "border-violet-300/50 bg-violet-300/10" : "border-transparent hover:bg-studio-panelHover"}`}><div className="truncate text-xs font-medium text-studio-text">{session.title}</div><div className="mt-1 text-[10px] text-studio-muted">{session.messages.length} 条消息</div></button>)}</div>}
            </div>
          </aside>

          <main className="flex min-h-0 flex-1 flex-col">
            <div className="flex flex-wrap items-center gap-2 border-b border-studio-border px-4 py-3 sm:px-5"><BookOpen className="h-4 w-4 shrink-0 text-studio-accent" /><select value={sourceId} onChange={(event) => { setSourceId(event.target.value); setChapterId(""); }} className="min-w-0 flex-1 rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text outline-none focus:border-studio-accent"><option value="">不使用原文上下文</option>{sources.map((source) => <option key={source.source_id} value={source.source_id}>{source.title}</option>)}</select><select value={chapterId} disabled={!selectedSource} onChange={(event) => setChapterId(event.target.value)} className="max-w-[40%] rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text outline-none disabled:opacity-50"><option value="">全文</option>{selectedSource?.chapters.map((chapter) => <option key={chapter.chapter_id} value={chapter.chapter_id}>{chapter.title}</option>)}</select><button type="button" disabled={!currentSession || !sourceId || busy || draftBusy} onClick={() => void generateDraft()} className="flex items-center gap-1.5 rounded-lg border border-violet-300/40 px-2.5 py-1.5 text-[11px] text-violet-200 hover:bg-violet-300/10 disabled:cursor-not-allowed disabled:opacity-50">{draftBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Bot className="h-3.5 w-3.5" />}生成剧本草稿</button></div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-6">
              {currentDraft && <section className="rounded-xl border border-violet-300/30 bg-violet-300/5 p-4"><div className="flex items-start justify-between gap-3"><div><div className="text-xs font-semibold text-violet-100">{currentDraft.content.title}</div><div className="mt-1 text-[10px] text-violet-200/70">剧本草稿 · {currentDraft.status} · v{currentDraft.revision ?? 1} · {currentDraft.content.scenes.length} 场 · {currentDraft.provider} / {currentDraft.model}</div></div><div className="flex flex-wrap justify-end gap-2"><span className="rounded-full border border-amber-300/30 px-2 py-1 text-[10px] text-amber-200">需人工确认</span>{currentDraft.status === "pending" && <button type="button" disabled={draftBusy} onClick={() => void decideDraft("approve")} className="rounded-lg bg-emerald-500/80 px-2.5 py-1.5 text-[11px] text-white disabled:opacity-50">批准</button>}{(currentDraft.status === "approved" || currentDraft.status === "partially_applied") && <button type="button" disabled={draftBusy} onClick={() => void decideDraft("apply")} className="rounded-lg bg-violet-500/80 px-2.5 py-1.5 text-[11px] text-white disabled:opacity-50">应用到项目</button>}</div></div><p className="mt-3 text-xs leading-5 text-studio-text/90">{currentDraft.content.logline}</p><div className="mt-3 space-y-2">{currentDraft.content.scenes.map((scene) => <details key={scene.scene_number} className="rounded-lg border border-studio-border bg-studio-panel/70 p-3" open={scene.scene_number === 1}><summary className="cursor-pointer text-xs font-medium text-studio-text"><span>第 {scene.scene_number} 场 · {scene.heading} · {scene.shots.length} 镜</span><button type="button" disabled={regeneratingScene !== null || busy || draftBusy} onClick={(event) => { event.preventDefault(); void regenerateScene(scene.scene_number); }} className="float-right rounded border border-violet-300/30 px-2 py-0.5 text-[10px] text-violet-200 hover:bg-violet-300/10 disabled:opacity-50">{regeneratingScene === scene.scene_number ? "生成中…" : "重生成本场"}</button></summary><p className="mt-2 text-[11px] leading-5 text-studio-muted">{scene.action}</p><div className="mt-2 space-y-2">{scene.shots.map((shot) => <div key={shot.shot_number} className="rounded-lg border border-studio-border/70 p-2 text-[11px] leading-5"><div className="text-studio-text">{shot.shot_number}. {shot.shot_type} · {shot.description}</div>{shot.action && <div className="mt-1 text-studio-muted">{shot.action}</div>}{shot.dialogue.map((line, index) => <div key={`${shot.shot_number}-${index}`} className="mt-1 text-cyan-200">{line.character}：{line.text}</div>)}</div>)}</div></details>)}</div>{currentDraft.applications?.some((item) => item.status === "applied") && <div className="mt-3 space-y-1 border-t border-studio-border pt-3"><div className="text-[10px] text-studio-muted">已应用场景（可撤销未生成媒体的场景壳）</div>{currentDraft.applications.filter((item) => item.status === "applied").map((item) => <div key={item.application_id} className="flex items-center justify-between gap-2 text-[11px] text-studio-text"><span>第 {item.scene_number} 场 · {item.scene_id}</span><button type="button" disabled={draftBusy} onClick={() => void undoApplication(item.application_id)} className="rounded border border-red-300/30 px-2 py-1 text-[10px] text-red-200 hover:bg-red-300/10 disabled:opacity-50">撤销</button></div>)}</div>}<div className="mt-3 text-[10px] text-studio-muted">原文范围：{currentDraft.source_id ?? "未指定"} / {currentDraft.chapter_id ?? "全文"}；应用前必须批准，应用只追加项目场景/镜头，不覆盖旧数据。</div></section>}
              {!currentSession ? <div className="flex h-full items-center justify-center text-center text-xs leading-6 text-studio-muted">先选择原文上下文，然后点击“新建”<br />或者直接在下方发送第一条消息。</div> : currentSession.messages.length === 0 ? <div className="flex h-full items-center justify-center text-center text-xs leading-6 text-studio-muted">这是一个空白创作对话。<br />可以问：概括这一章、分析人物动机、设计分场或改写成影视对白。</div> : currentSession.messages.map((message) => <div key={message.message_id} className={`flex ${message.role === "user" ? "justify-end" : "justify-start"}`}><div className={`max-w-[90%] rounded-2xl px-4 py-3 text-xs leading-6 ${message.role === "user" ? "bg-studio-accent text-white" : "border border-studio-border bg-studio-panel text-studio-text"}`}><div className="whitespace-pre-wrap">{message.content}</div>{message.role === "assistant" && message.provider && <div className="mt-2 text-[10px] text-studio-muted">{message.provider} · {message.model}</div>}</div></div>)}
            </div>
            {error && <div className="flex items-start gap-2 border-t border-amber-400/20 bg-amber-400/5 px-4 py-2 text-xs text-amber-200 sm:px-5"><AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</div>}
            {config && !config.available && !loading && <div className="border-t border-amber-400/20 bg-amber-400/5 px-4 py-2 text-[11px] text-amber-200 sm:px-5">模型服务当前不可达（{config.status}）。默认会尝试本机 Ollama 的 <code>qwen3:8b</code>；请启动服务并配置 `CREATION_LLM_BASE_URL` / `CREATION_LLM_MODEL`，或切换到 Dify provider。当前单次上下文上限约 {config.context_limit_chars} 字符。</div>}
            <div className="border-t border-studio-border p-3 sm:p-4"><div className="flex items-end gap-2 rounded-xl border border-studio-border bg-studio-panel p-2 focus-within:border-studio-accent"><textarea value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); void send(); } }} placeholder="和创作助手讨论原文、人物、结构或改编方向…（Ctrl/Cmd+Enter 发送）" rows={3} className="min-h-[72px] flex-1 resize-none bg-transparent px-2 py-1 text-xs leading-6 text-studio-text outline-none placeholder:text-studio-muted" /><button type="button" disabled={busy || !draft.trim()} onClick={() => void send()} className="rounded-lg bg-violet-500 p-2.5 text-white hover:bg-violet-400 disabled:cursor-not-allowed disabled:opacity-50" aria-label="发送消息">{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}</button></div></div>
          </main>
        </div>
      </div>
    </div>
  );
}
