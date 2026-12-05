"use client";

import { useEffect, useMemo, useState } from "react";
import { Bot, Check, Loader2, Plus, Send, ThumbsDown, X } from "lucide-react";
import {
  createDirectorSession,
  decideDirectorCard,
  fetchDirectorSessions,
  sendDirectorMessage,
  updateDirectorSession,
  type DirectorContext,
  type DirectorScope,
  type DirectorSession,
} from "@/lib/api";

interface Props {
  projectId: string;
  onClose: () => void;
}

const EMPTY_CONTEXT: DirectorContext = {
  scope: "project",
  focus: "",
  scene_ids: [],
  shot_ids: [],
  asset_ids: [],
};

function splitIds(value: string): string[] {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

export function AIDirectorPanel({ projectId, onClose }: Props) {
  const [sessions, setSessions] = useState<DirectorSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [contextDraft, setContextDraft] = useState<DirectorContext>(EMPTY_CONTEXT);
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [savingContext, setSavingContext] = useState(false);
  const [error, setError] = useState("");

  const activeSession = useMemo(
    () => sessions.find((session) => session.id === activeSessionId) || null,
    [activeSessionId, sessions],
  );

  const replaceSession = (next: DirectorSession) => {
    setSessions((current) => {
      const found = current.some((session) => session.id === next.id);
      return found ? current.map((session) => session.id === next.id ? next : session) : [next, ...current];
    });
    setActiveSessionId(next.id);
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchDirectorSessions(projectId)
      .then(async (loaded) => {
        if (!active) return;
        if (loaded.length) {
          setSessions(loaded);
          setActiveSessionId(loaded[0].id);
          return;
        }
        const created = await createDirectorSession(projectId);
        if (!active) return;
        setSessions([created]);
        setActiveSessionId(created.id);
      })
      .catch((reason) => {
        if (active) setError(reason instanceof Error ? reason.message : "导演会话加载失败");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [projectId]);

  useEffect(() => {
    if (!activeSession) return;
    setContextDraft(activeSession.context);
  }, [activeSession?.id]);

  const createSession = async () => {
    try {
      setError("");
      const created = await createDirectorSession(projectId, { title: "新导演会话" });
      replaceSession(created);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建导演会话失败");
    }
  };

  const saveContext = async () => {
    if (!activeSession) return;
    try {
      setSavingContext(true);
      setError("");
      const updated = await updateDirectorSession(projectId, activeSession.id, { context: contextDraft });
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存导演上下文失败");
    } finally {
      setSavingContext(false);
    }
  };

  const send = async () => {
    const content = message.trim();
    if (!activeSession || !content || sending) return;
    try {
      setSending(true);
      setError("");
      const updated = await sendDirectorMessage(projectId, activeSession.id, content);
      replaceSession(updated);
      setMessage("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "发送导演消息失败");
    } finally {
      setSending(false);
    }
  };

  const decide = async (cardId: string, status: "accepted" | "rejected") => {
    if (!activeSession) return;
    try {
      setError("");
      const updated = await decideDirectorCard(projectId, activeSession.id, cardId, status);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "更新导演卡片状态失败");
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm">
      <section className="flex h-full max-h-[900px] w-full max-w-[1500px] min-w-0 flex-col overflow-hidden rounded-2xl border border-studio-border bg-studio-bg shadow-2xl">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-studio-border bg-studio-panel/80 px-4">
          <Bot className="h-4 w-4 text-cyan-300" />
          <div>
            <h2 className="text-sm font-semibold text-studio-text">项目 AI 导演</h2>
            <p className="text-[10px] text-studio-muted">只生成结构化建议，不直接改项目、不启动生成任务</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" onClick={() => void createSession()}
              className="flex items-center gap-1 rounded-md border border-cyan-400/30 px-2 py-1 text-[10px] text-cyan-200 hover:border-cyan-300/60">
              <Plus className="h-3 w-3" />新会话
            </button>
            <button type="button" onClick={onClose} className="rounded-md p-1.5 text-studio-muted hover:bg-white/10 hover:text-studio-text" title="关闭导演台">
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>

        {error && <div className="shrink-0 border-b border-red-400/20 bg-red-950/30 px-4 py-2 text-[10px] text-red-200">{error}</div>}

        <div className="flex min-h-0 flex-1">
          <aside className="flex w-56 shrink-0 flex-col border-r border-studio-border bg-studio-panel/30">
            <div className="border-b border-studio-border px-3 py-2 text-[10px] uppercase tracking-wider text-studio-muted">会话</div>
            <div className="flex-1 overflow-y-auto p-2">
              {loading ? <div className="flex justify-center p-4"><Loader2 className="h-4 w-4 animate-spin text-cyan-300" /></div> : sessions.map((session) => (
                <button key={session.id} type="button" onClick={() => setActiveSessionId(session.id)}
                  className={`mb-1 w-full rounded-md px-2 py-2 text-left ${activeSessionId === session.id ? "bg-cyan-500/20 text-cyan-100" : "text-studio-muted hover:bg-white/5 hover:text-studio-text"}`}>
                  <p className="truncate text-xs">{session.title}</p>
                  <p className="mt-1 text-[9px]">{session.messages.length} 条消息 · {session.cards.length} 张卡</p>
                </button>
              ))}
            </div>
          </aside>

          <main className="flex min-w-0 flex-1 flex-col">
            {activeSession ? (
              <>
                <div className="shrink-0 border-b border-studio-border bg-studio-panel/30 p-3">
                  <div className="grid grid-cols-12 gap-2">
                    <label className="col-span-2 text-[10px] text-studio-muted">上下文范围
                      <select value={contextDraft.scope} onChange={(event) => setContextDraft((current) => ({ ...current, scope: event.target.value as DirectorScope }))}
                        className="mt-1 h-7 w-full rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none">
                        <option value="project">项目</option><option value="screenplay">剧本</option><option value="scene">场景</option><option value="shot">镜头</option>
                      </select>
                    </label>
                    <label className="col-span-5 text-[10px] text-studio-muted">创作焦点
                      <input value={contextDraft.focus} onChange={(event) => setContextDraft((current) => ({ ...current, focus: event.target.value }))}
                        placeholder="例如：雨夜车站的悬疑节奏" className="mt-1 h-7 w-full rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none" />
                    </label>
                    <label className="col-span-5 text-[10px] text-studio-muted">关联 ID（逗号分隔）
                      <input value={contextDraft.scope === "scene" ? contextDraft.scene_ids.join(", ") : contextDraft.scope === "shot" ? contextDraft.shot_ids.join(", ") : contextDraft.asset_ids.join(", ")}
                        onChange={(event) => setContextDraft((current) => current.scope === "scene"
                          ? { ...current, scene_ids: splitIds(event.target.value) }
                          : current.scope === "shot" ? { ...current, shot_ids: splitIds(event.target.value) }
                          : { ...current, asset_ids: splitIds(event.target.value) })}
                        placeholder="可选" className="mt-1 h-7 w-full rounded-md border border-studio-border bg-studio-bg px-2 text-[10px] text-studio-text outline-none" />
                    </label>
                  </div>
                  <div className="mt-2 flex items-center gap-2">
                    <button type="button" disabled={savingContext} onClick={() => void saveContext()}
                      className="rounded-md border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:border-cyan-400/50 hover:text-cyan-100 disabled:opacity-40">{savingContext ? "保存中…" : "保存上下文"}</button>
                    <span className="text-[9px] text-studio-muted">接受卡片只更新会话状态，后续写入项目需单独的审批流程。</span>
                  </div>
                </div>
                <div className="flex-1 space-y-3 overflow-y-auto p-4">
                  {!activeSession.messages.length && <p className="py-8 text-center text-xs text-studio-muted">向导演描述创意、剧本问题或镜头目标。</p>}
                  {activeSession.messages.map((item) => (
                    <div key={item.id} className={`flex ${item.role === "user" ? "justify-end" : "justify-start"}`}>
                      <div className={`max-w-[85%] rounded-xl px-3 py-2 text-xs leading-5 ${item.role === "user" ? "bg-studio-accent/20 text-studio-text" : "border border-cyan-400/20 bg-cyan-950/20 text-cyan-50"}`}>
                        <p className="mb-1 text-[9px] uppercase tracking-wider text-studio-muted">{item.role === "user" ? "你" : "导演"} · {formatTime(item.created_at)}</p>
                        <p className="whitespace-pre-wrap">{item.content}</p>
                      </div>
                    </div>
                  ))}
                </div>
                <div className="shrink-0 border-t border-studio-border bg-studio-panel/30 p-3">
                  <div className="flex items-end gap-2">
                    <textarea value={message} onChange={(event) => setMessage(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(); } }}
                      rows={2} placeholder="描述你的创作意图…（Enter 发送，Shift+Enter 换行）" className="min-h-14 flex-1 resize-none rounded-md border border-studio-border bg-studio-bg px-3 py-2 text-xs text-studio-text outline-none focus:border-cyan-400" />
                    <button type="button" disabled={sending || !message.trim()} onClick={() => void send()}
                      className="flex h-9 items-center gap-1 rounded-md bg-cyan-500/20 px-3 text-xs text-cyan-100 hover:bg-cyan-500/30 disabled:cursor-not-allowed disabled:opacity-40">
                      {sending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}发送
                    </button>
                  </div>
                </div>
              </>
            ) : <div className="flex flex-1 items-center justify-center text-xs text-studio-muted">正在加载导演会话…</div>}
          </main>

          <aside className="flex w-80 shrink-0 flex-col border-l border-studio-border bg-studio-panel/20">
            <div className="border-b border-studio-border px-3 py-2 text-[10px] uppercase tracking-wider text-studio-muted">结构化创作卡片</div>
            <div className="flex-1 space-y-2 overflow-y-auto p-3">
              {!activeSession?.cards.length && <p className="py-8 text-center text-xs text-studio-muted">导演回复后，候选方案会出现在这里。</p>}
              {activeSession?.cards.slice().reverse().map((card) => (
                <article key={card.id} className="rounded-lg border border-studio-border bg-studio-panel/60 p-3">
                  <div className="flex items-start gap-2">
                    <div className="min-w-0 flex-1"><h3 className="text-xs font-semibold text-studio-text">{card.title}</h3><p className="mt-1 text-[9px] text-studio-muted">{card.kind} · {card.status}</p></div>
                    {card.status === "accepted" ? <Check className="h-3.5 w-3.5 text-emerald-300" /> : card.status === "rejected" ? <ThumbsDown className="h-3.5 w-3.5 text-red-300" /> : null}
                  </div>
                  <pre className="mt-2 max-h-48 overflow-auto rounded-md bg-studio-bg/80 p-2 font-mono text-[9px] leading-4 text-studio-muted">{JSON.stringify(card.payload, null, 2)}</pre>
                  {card.status === "proposed" && (
                    <div className="mt-2 flex gap-2">
                      <button type="button" onClick={() => void decide(card.id, "accepted")} className="flex items-center gap-1 rounded-md bg-emerald-500/15 px-2 py-1 text-[10px] text-emerald-200 hover:bg-emerald-500/25"><Check className="h-3 w-3" />确认建议</button>
                      <button type="button" onClick={() => void decide(card.id, "rejected")} className="flex items-center gap-1 rounded-md border border-red-400/30 px-2 py-1 text-[10px] text-red-200 hover:bg-red-500/15"><ThumbsDown className="h-3 w-3" />拒绝</button>
                    </div>
                  )}
                </article>
              ))}
            </div>
          </aside>
        </div>
      </section>
    </div>
  );
}
