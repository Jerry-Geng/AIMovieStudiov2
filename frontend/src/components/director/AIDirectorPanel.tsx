"use client";

import { useEffect, useMemo, useState } from "react";
import { Bot, Check, ChevronDown, ChevronUp, Loader2, Plus, RotateCcw, Send, ThumbsDown, X } from "lucide-react";
import {
  applyScreenplayPlan,
  applyChangeSet,
  createAssetPlan,
  createChangeSet,
  createCreativePlan,
  createDirectorSession,
  createPromptPlan,
  createScreenplayPlan,
  decideCreativeBlock,
  decideChange,
  decideDirectorCard,
  fetchDirectorSessions,
  rewriteCreativeBlock,
  rollbackCreativeBlock,
  sendDirectorMessage,
  undoChangeSet,
  updatePromptPlan,
  updateScreenplayPlan,
  updateDirectorSession,
  type CreativeBlock,
  type ChangeEntityType,
  type DirectorContext,
  type DirectorScope,
  type DirectorSession,
  type PromptPlanEntry,
  type ScreenplayPlan,
  type ScreenplayScenePlan,
} from "@/lib/api";
import { DirectorCommandSummary } from "./DirectorCommandSummary";

interface Props {
  projectId: string;
  onClose: () => void;
  onProjectChanged?: () => void | Promise<void>;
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

function parseChangeValue(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

export function AIDirectorPanel({ projectId, onClose, onProjectChanged }: Props) {
  const [sessions, setSessions] = useState<DirectorSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [contextDraft, setContextDraft] = useState<DirectorContext>(EMPTY_CONTEXT);
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [savingContext, setSavingContext] = useState(false);
  const [idea, setIdea] = useState("");
  const [creativeBusy, setCreativeBusy] = useState(false);
  const [rewriteDrafts, setRewriteDrafts] = useState<Record<string, string>>({});
  const [screenplayDraft, setScreenplayDraft] = useState<ScreenplayScenePlan[] | null>(null);
  const [promptModelId, setPromptModelId] = useState("qwen_image");
  const [promptNegative, setPromptNegative] = useState("low quality, blurry, deformed, extra limbs, inconsistent identity, watermark, text");
  const [promptDraft, setPromptDraft] = useState<PromptPlanEntry[] | null>(null);
  const [changeTitle, setChangeTitle] = useState("导演变更建议");
  const [changeEntityType, setChangeEntityType] = useState<ChangeEntityType>("scene");
  const [changeEntityId, setChangeEntityId] = useState("");
  const [changeFieldPath, setChangeFieldPath] = useState("description");
  const [changeBefore, setChangeBefore] = useState("null");
  const [changeAfter, setChangeAfter] = useState("null");
  const [changeReason, setChangeReason] = useState("");
  const [error, setError] = useState("");

  const activeSession = useMemo(
    () => sessions.find((session) => session.id === activeSessionId) || null,
    [activeSessionId, sessions],
  );
  const activePlan = useMemo(
    () => activeSession?.creative_plans?.[activeSession.creative_plans.length - 1] || null,
    [activeSession],
  );
  const activeScreenplayPlan = useMemo(
    () => activeSession?.screenplay_plans?.slice().reverse().find((plan) => plan.creative_plan_id === activePlan?.id) || null,
    [activePlan?.id, activeSession],
  );
  const activeAssetPlan = useMemo(
    () => activeSession?.asset_plans?.slice().reverse().find((plan) => plan.screenplay_plan_id === activeScreenplayPlan?.id) || null,
    [activeScreenplayPlan?.id, activeSession],
  );
  const activePromptPlan = useMemo(
    () => activeSession?.prompt_plans?.slice().reverse().find((plan) => plan.screenplay_plan_id === activeScreenplayPlan?.id) || null,
    [activeScreenplayPlan?.id, activeSession],
  );
  const activeChangeSet = useMemo(
    () => activeSession?.change_sets?.[activeSession.change_sets.length - 1] || null,
    [activeSession],
  );

  useEffect(() => {
    if (!activeScreenplayPlan) {
      setScreenplayDraft(null);
      return;
    }
    setScreenplayDraft(activeScreenplayPlan.scenes.map((scene) => ({
      ...scene,
      shots: scene.shots.map((shot) => ({ ...shot })),
    })));
  }, [activeScreenplayPlan?.id, activeScreenplayPlan?.updated_at]);

  useEffect(() => {
    if (!activePromptPlan) {
      setPromptDraft(null);
      return;
    }
    setPromptModelId(activePromptPlan.model_id);
    setPromptDraft(activePromptPlan.entries.map((entry) => ({
      ...entry,
      reference_order: entry.reference_order.map((reference) => ({ ...reference })),
      model_capabilities: { ...entry.model_capabilities },
      driver_request: { ...entry.driver_request },
    })));
  }, [activePromptPlan?.id, activePromptPlan?.updated_at]);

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

  const createPlan = async () => {
    const content = idea.trim();
    if (!activeSession || !content || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await createCreativePlan(projectId, activeSession.id, content);
      replaceSession(updated);
      setIdea("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建创作计划失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const decideCreative = async (planId: string, blockId: string, status: "accepted" | "rejected") => {
    if (!activeSession || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await decideCreativeBlock(projectId, activeSession.id, planId, blockId, status);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "更新创作块状态失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const rewriteCreative = async (planId: string, block: CreativeBlock) => {
    const instruction = rewriteDrafts[block.id]?.trim() || "";
    if (!activeSession || !instruction || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await rewriteCreativeBlock(projectId, activeSession.id, planId, block.id, instruction);
      replaceSession(updated);
      setRewriteDrafts((current) => ({ ...current, [block.id]: "" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "改写创作块失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const rollbackCreative = async (planId: string, blockId: string) => {
    if (!activeSession || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await rollbackCreativeBlock(projectId, activeSession.id, planId, blockId);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "回滚创作块失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const createScreenplay = async (creativePlanId: string) => {
    if (!activeSession || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await createScreenplayPlan(projectId, activeSession.id, creativePlanId);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "生成场景和镜头计划失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const createAssetMatchingPlan = async () => {
    if (!activeSession || !activeScreenplayPlan || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await createAssetPlan(projectId, activeSession.id, activeScreenplayPlan.id);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "提取资产匹配计划失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const compilePrompts = async () => {
    if (!activeSession || !activeScreenplayPlan || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await createPromptPlan(projectId, activeSession.id, activeScreenplayPlan.id, {
        model_id: promptModelId.trim() || "qwen_image",
        model_capabilities: { supports_negative: true, supports_ordered_references: true },
        negative_prompt: promptNegative,
      });
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "编译镜头提示词失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const updatePromptEntry = (entryId: string, field: "positive_prompt" | "negative_prompt", value: string) => {
    setPromptDraft((current) => current?.map((entry) => entry.id === entryId ? { ...entry, [field]: value } : entry) || null);
  };

  const movePromptReference = (entryId: string, index: number, delta: number) => {
    setPromptDraft((current) => current?.map((entry) => {
      if (entry.id !== entryId) return entry;
      const target = index + delta;
      if (target < 0 || target >= entry.reference_order.length) return entry;
      const references = entry.reference_order.map((reference) => ({ ...reference }));
      [references[index], references[target]] = [references[target], references[index]];
      return { ...entry, reference_order: references.map((reference, order) => ({ ...reference, order })) };
    }) || null);
  };

  const savePromptDraft = async () => {
    if (!activeSession || !activePromptPlan || !promptDraft || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await updatePromptPlan(projectId, activeSession.id, activePromptPlan.id, promptDraft);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存镜头提示词失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const createChangeProposal = async () => {
    if (!activeSession || !changeEntityId.trim() || !changeFieldPath.trim() || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await createChangeSet(projectId, activeSession.id, {
        title: changeTitle,
        source: "director-panel",
        changes: [{
          entity_type: changeEntityType,
          entity_id: changeEntityId.trim(),
          field_path: changeFieldPath.trim(),
          before: parseChangeValue(changeBefore),
          after: parseChangeValue(changeAfter),
          reason: changeReason.trim(),
        }],
      });
      replaceSession(updated);
      setChangeEntityId("");
      setChangeReason("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建变更建议失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const decideChangeProposal = async (changeId: string, status: "accepted" | "rejected") => {
    if (!activeSession || !activeChangeSet || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await decideChange(projectId, activeSession.id, activeChangeSet.id, changeId, status);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "更新变更状态失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const applyChangeProposal = async () => {
    if (!activeSession || !activeChangeSet || creativeBusy) return;
    if (!window.confirm("确认批量应用所有已接受的变更？应用后仍可按 before 快照撤销。")) return;
    try {
      setCreativeBusy(true);
      setError("");
      const result = await applyChangeSet(projectId, activeSession.id, activeChangeSet.id);
      replaceSession(result.session);
      await onProjectChanged?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "应用变更集失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const undoChangeProposal = async () => {
    if (!activeSession || !activeChangeSet || creativeBusy) return;
    if (!window.confirm("确认撤销该变更集最近已应用的变更？当前数据若已被其他操作修改，撤销会被拒绝。")) return;
    try {
      setCreativeBusy(true);
      setError("");
      const result = await undoChangeSet(projectId, activeSession.id, activeChangeSet.id);
      replaceSession(result.session);
      await onProjectChanged?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "撤销变更集失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const updateScreenplayScene = (sceneId: string, field: "name" | "description", value: string) => {
    setScreenplayDraft((current) => current?.map((scene) => scene.id === sceneId ? { ...scene, [field]: value } : scene) || null);
  };

  const updateScreenplayShot = (
    sceneId: string,
    shotId: string,
    field: "name" | "shot_type" | "description" | "duration_seconds",
    value: string,
  ) => {
    setScreenplayDraft((current) => current?.map((scene) => scene.id !== sceneId ? scene : {
      ...scene,
      shots: scene.shots.map((shot) => {
        if (shot.id !== shotId) return shot;
        if (field === "duration_seconds") {
          if (!value.trim()) return { ...shot, duration_seconds: null };
          const duration = Number(value);
          if (!Number.isFinite(duration) || duration < 1 || duration > 30) return shot;
          return { ...shot, duration_seconds: duration };
        }
        return { ...shot, [field]: value };
      }),
    }) || null);
  };

  const saveScreenplayDraft = async () => {
    if (!activeSession || !activeScreenplayPlan || !screenplayDraft || creativeBusy) return;
    try {
      setCreativeBusy(true);
      setError("");
      const updated = await updateScreenplayPlan(projectId, activeSession.id, activeScreenplayPlan.id, screenplayDraft);
      replaceSession(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存场景和镜头计划失败");
    } finally {
      setCreativeBusy(false);
    }
  };

  const applyScreenplay = async () => {
    if (!activeSession || !activeScreenplayPlan || activeScreenplayPlan.status !== "draft" || creativeBusy) return;
    if (!window.confirm("确认将当前场景和镜头计划写入项目分镜？这会创建新的场景和镜头记录。")) return;
    try {
      setCreativeBusy(true);
      setError("");
      const saved = screenplayDraft
        ? await updateScreenplayPlan(projectId, activeSession.id, activeScreenplayPlan.id, screenplayDraft)
        : activeSession;
      const result = await applyScreenplayPlan(projectId, saved.id, activeScreenplayPlan.id);
      replaceSession(result.session);
      await onProjectChanged?.();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "写入项目分镜失败");
    } finally {
      setCreativeBusy(false);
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

        <DirectorCommandSummary session={activeSession} />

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
                <div id="director-conversation" className="flex-1 space-y-3 overflow-y-auto p-4">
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
            <div className="border-b border-studio-border px-3 py-2 text-[10px] uppercase tracking-wider text-studio-muted">导演工作台</div>
            <div className="flex-1 space-y-2 overflow-y-auto p-3">
              <section id="director-creative-plan" className="space-y-2 rounded-lg border border-cyan-400/20 bg-cyan-950/10 p-3">
                <div>
                  <h3 className="text-xs font-semibold text-cyan-100">一句话创意 → 剧本</h3>
                  <p className="mt-1 text-[9px] leading-4 text-studio-muted">拆成主题、人物、世界观、场景大纲和剧本草稿；每块只改会话草稿。</p>
                </div>
                <textarea value={idea} onChange={(event) => setIdea(event.target.value)} rows={3}
                  placeholder="例如：一名修复旧收音机的人收到未来的求救信号…"
                  className="w-full resize-none rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text outline-none focus:border-cyan-400" />
                <button type="button" disabled={creativeBusy || !idea.trim()} onClick={() => void createPlan()}
                  className="flex items-center gap-1 rounded-md bg-cyan-500/20 px-2 py-1 text-[10px] text-cyan-100 hover:bg-cyan-500/30 disabled:cursor-not-allowed disabled:opacity-40">
                  {creativeBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Bot className="h-3 w-3" />}拆解创意
                </button>
                {activePlan && (
                  <div className="space-y-2 border-t border-cyan-400/15 pt-2">
                    <div className="text-[9px] text-studio-muted">最新计划 · {activePlan.idea}</div>
                    {activePlan.blocks.map((block) => (
                      <article key={block.id} className="rounded-md border border-studio-border bg-studio-panel/70 p-2">
                        <div className="flex items-start gap-1">
                          <div className="min-w-0 flex-1">
                            <h4 className="text-[10px] font-semibold text-studio-text">{block.title}</h4>
                            <p className="mt-0.5 text-[9px] text-studio-muted">{block.kind} · {block.status} · {block.revisions.length} 个版本</p>
                          </div>
                          {block.status === "accepted" ? <Check className="h-3 w-3 text-emerald-300" /> : block.status === "rejected" ? <ThumbsDown className="h-3 w-3 text-red-300" /> : null}
                        </div>
                        <pre className="mt-1.5 max-h-36 overflow-auto rounded bg-studio-bg/80 p-1.5 font-mono text-[8px] leading-3.5 text-studio-muted">{JSON.stringify(block.content, null, 2) ?? ""}</pre>
                        <div className="mt-1.5 flex flex-wrap gap-1">
                          {block.status === "proposed" && <>
                            <button type="button" disabled={creativeBusy} onClick={() => void decideCreative(activePlan.id, block.id, "accepted")}
                              className="flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-1 text-[9px] text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-40"><Check className="h-2.5 w-2.5" />确认</button>
                            <button type="button" disabled={creativeBusy} onClick={() => void decideCreative(activePlan.id, block.id, "rejected")}
                              className="flex items-center gap-1 rounded border border-red-400/30 px-1.5 py-1 text-[9px] text-red-200 hover:bg-red-500/15 disabled:opacity-40"><ThumbsDown className="h-2.5 w-2.5" />拒绝</button>
                          </>}
                          {block.revisions.length > 1 && <button type="button" disabled={creativeBusy} onClick={() => void rollbackCreative(activePlan.id, block.id)}
                            className="flex items-center gap-1 rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-cyan-100 disabled:opacity-40"><RotateCcw className="h-2.5 w-2.5" />回滚上一版</button>}
                        </div>
                        <div className="mt-1.5 flex gap-1">
                          <input value={rewriteDrafts[block.id] || ""} onChange={(event) => setRewriteDrafts((current) => ({ ...current, [block.id]: event.target.value }))}
                            placeholder="告诉导演怎么改…" className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-cyan-400" />
                          <button type="button" disabled={creativeBusy || !rewriteDrafts[block.id]?.trim()} onClick={() => void rewriteCreative(activePlan.id, block)}
                            className="rounded bg-cyan-500/15 px-1.5 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/25 disabled:opacity-40">改写</button>
                        </div>
                        {block.kind === "screenplay" && (
                          <div className="mt-1.5 border-t border-studio-border pt-1.5">
                            {activeScreenplayPlan ? (
                              <p className="text-[9px] text-cyan-200">已生成场景/镜头计划 · {activeScreenplayPlan.status === "draft" ? "待编辑审批" : "已写入分镜"}</p>
                            ) : (
                              <button type="button" disabled={creativeBusy} onClick={() => void createScreenplay(activePlan.id)}
                                className="flex items-center gap-1 rounded bg-violet-500/15 px-1.5 py-1 text-[9px] text-violet-200 hover:bg-violet-500/25 disabled:opacity-40">生成场景/镜头计划</button>
                            )}
                          </div>
                        )}
                      </article>
                    ))}
                  </div>
                )}
              </section>
              {activeScreenplayPlan && screenplayDraft && (
                <section id="director-screenplay-plan" className="space-y-2 rounded-lg border border-violet-400/25 bg-violet-950/10 p-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-xs font-semibold text-violet-100">场景 / 镜头计划</h3>
                      <span className="text-[9px] text-studio-muted">{activeScreenplayPlan.status === "draft" ? "草稿" : "已写入分镜"}</span>
                      <button type="button" disabled={creativeBusy} onClick={() => void createAssetMatchingPlan()}
                        className="ml-auto rounded bg-amber-500/15 px-1.5 py-1 text-[9px] text-amber-200 hover:bg-amber-500/25 disabled:opacity-40">{activeAssetPlan ? "重新提取资产" : "提取资产匹配"}</button>
                      <button type="button" disabled={creativeBusy} onClick={() => void compilePrompts()}
                        className="rounded bg-cyan-500/15 px-1.5 py-1 text-[9px] text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-40">{activePromptPlan ? "重新编译提示词" : "编译提示词"}</button>
                    </div>
                    <p className="mt-1 text-[9px] leading-4 text-studio-muted">先编辑并保存；只有显式审批后才会创建项目场景和镜头。</p>
                  </div>
                  {screenplayDraft.map((scene) => (
                    <article key={scene.id} className="space-y-1.5 rounded-md border border-studio-border bg-studio-panel/70 p-2">
                      <input value={scene.name} disabled={activeScreenplayPlan.status !== "draft"}
                        onChange={(event) => updateScreenplayScene(scene.id, "name", event.target.value)}
                        className="w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px] font-semibold text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" />
                      <textarea value={scene.description} disabled={activeScreenplayPlan.status !== "draft"} rows={2}
                        onChange={(event) => updateScreenplayScene(scene.id, "description", event.target.value)}
                        placeholder="场景描述"
                        className="w-full resize-none rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" />
                      <p className="pt-1 text-[9px] text-studio-muted">{scene.heading || scene.screenplay_location || "未命名场景"} · {scene.shots.length} 个镜头</p>
                      {scene.shots.map((shot) => (
                        <div key={shot.id} className="space-y-1 rounded border border-studio-border/70 bg-studio-bg/60 p-1.5">
                          <div className="flex gap-1">
                            <input value={shot.name} disabled={activeScreenplayPlan.status !== "draft"}
                              onChange={(event) => updateScreenplayShot(scene.id, shot.id, "name", event.target.value)}
                              className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" />
                            <input value={shot.shot_type} disabled={activeScreenplayPlan.status !== "draft"}
                              onChange={(event) => updateScreenplayShot(scene.id, shot.id, "shot_type", event.target.value)}
                              className="w-24 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" title="镜头类型" />
                            <input type="number" min={1} max={30} step={0.5} value={shot.duration_seconds ?? ""} disabled={activeScreenplayPlan.status !== "draft"}
                              onChange={(event) => updateScreenplayShot(scene.id, shot.id, "duration_seconds", event.target.value)}
                              className="w-12 rounded border border-studio-border bg-studio-bg px-1 py-1 text-[9px] text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" title="时长（秒）" />
                          </div>
                          <textarea value={shot.description} disabled={activeScreenplayPlan.status !== "draft"} rows={2}
                            onChange={(event) => updateScreenplayShot(scene.id, shot.id, "description", event.target.value)}
                            placeholder="镜头动作、对白和环境"
                            className="w-full resize-none rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-violet-400 disabled:opacity-60" />
                        </div>
                      ))}
                    </article>
                  ))}
                  {activeScreenplayPlan.status === "draft" ? (
                    <div className="flex gap-1.5 pt-1">
                      <button type="button" disabled={creativeBusy} onClick={() => void saveScreenplayDraft()}
                        className="flex-1 rounded bg-violet-500/20 px-2 py-1.5 text-[9px] text-violet-100 hover:bg-violet-500/30 disabled:opacity-40">保存计划</button>
                      <button type="button" disabled={creativeBusy || !screenplayDraft.length} onClick={() => void applyScreenplay()}
                        className="flex-1 rounded bg-emerald-500/20 px-2 py-1.5 text-[9px] text-emerald-100 hover:bg-emerald-500/30 disabled:opacity-40">审批并写入分镜</button>
                    </div>
                  ) : <p className="pt-1 text-[9px] text-emerald-200">已写入项目分镜：{activeScreenplayPlan.applied_scene_ids.length} 个场景，{activeScreenplayPlan.applied_shot_ids.length} 个镜头。</p>}
                  {activeAssetPlan && (
                    <div className="space-y-1.5 border-t border-amber-400/20 pt-2">
                      <div className="flex items-center justify-between">
                        <h4 className="text-[10px] font-semibold text-amber-100">资产关联分析</h4>
                        <span className="text-[9px] text-studio-muted">{activeAssetPlan.items.length} 项 · 仅建议</span>
                      </div>
                      {activeAssetPlan.items.length ? activeAssetPlan.items.map((item) => (
                        <article key={item.id} className="rounded border border-studio-border bg-studio-bg/60 p-1.5">
                          <div className="flex items-center gap-1">
                            <span className="min-w-0 flex-1 truncate text-[9px] text-studio-text">{item.name}</span>
                            <span className={`rounded px-1 py-0.5 text-[8px] ${item.match_type === "exact" ? "bg-emerald-500/15 text-emerald-200" : item.match_type === "candidate" ? "bg-amber-500/15 text-amber-200" : "bg-violet-500/15 text-violet-200"}`}>{item.kind} · {item.match_type === "exact" ? "唯一匹配" : item.match_type === "candidate" ? "候选匹配" : "新建草稿"}</span>
                          </div>
                          <p className="mt-1 text-[8px] leading-3.5 text-studio-muted">理由：{item.reasons.join("；") || "待补充"}</p>
                          {item.conflicts.length > 0 && <p className="mt-1 text-[8px] leading-3.5 text-red-200">冲突：{item.conflicts.join("；")}</p>}
                          {item.candidates.length > 0 && <p className="mt-1 text-[8px] leading-3.5 text-cyan-200">候选：{item.candidates.map((candidate) => `${candidate.asset_name} (${Math.round(candidate.score * 100)}%)`).join("、")}</p>}
                          {item.match_type === "new" && <pre className="mt-1 max-h-20 overflow-auto rounded bg-studio-panel/80 p-1 font-mono text-[8px] leading-3 text-studio-muted">{JSON.stringify(item.proposed_asset, null, 2)}</pre>}
                        </article>
                      )) : <p className="text-[9px] text-studio-muted">没有从当前草稿提取到可匹配实体。</p>}
                    </div>
                  )}
                  {activePromptPlan && promptDraft && (
                    <div className="space-y-2 border-t border-cyan-400/20 pt-2">
                      <div className="flex items-center gap-1">
                        <h4 className="text-[10px] font-semibold text-cyan-100">镜头提示词编译器</h4>
                        <span className="text-[9px] text-studio-muted">{promptDraft.length} 个镜头 · 保存后同步 driver_request</span>
                      </div>
                      <div className="flex gap-1">
                        <input value={promptModelId} onChange={(event) => setPromptModelId(event.target.value)}
                          className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-cyan-400" placeholder="模型 ID" />
                        <input value={promptNegative} onChange={(event) => setPromptNegative(event.target.value)}
                          className="min-w-0 flex-[2] rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-cyan-400" placeholder="重新编译时的默认负向提示词" />
                      </div>
                      {promptDraft.map((entry) => (
                        <article key={entry.id} className="space-y-1.5 rounded border border-studio-border bg-studio-bg/60 p-1.5">
                          <div className="flex items-center gap-1">
                            <span className="min-w-0 flex-1 truncate text-[9px] text-studio-text">场景 {entry.scene_number} · {entry.shot_name}</span>
                            <span className="text-[8px] text-studio-muted">{entry.model_id}</span>
                          </div>
                          <textarea value={entry.positive_prompt} onChange={(event) => updatePromptEntry(entry.id, "positive_prompt", event.target.value)} rows={4}
                            className="w-full resize-y rounded border border-studio-border bg-studio-panel/70 px-1.5 py-1 text-[9px] leading-3.5 text-studio-text outline-none focus:border-cyan-400" placeholder="正向提示词" />
                          <textarea value={entry.negative_prompt} onChange={(event) => updatePromptEntry(entry.id, "negative_prompt", event.target.value)} rows={2}
                            className="w-full resize-y rounded border border-studio-border bg-studio-panel/70 px-1.5 py-1 text-[9px] leading-3.5 text-studio-text outline-none focus:border-cyan-400" placeholder="负向提示词" />
                          <div>
                            <p className="mb-1 text-[8px] text-studio-muted">参考图顺序（上移/下移可调整最终发送顺序）</p>
                            {entry.reference_order.length ? entry.reference_order.map((reference, index) => (
                              <div key={`${entry.id}-${reference.asset_id}`} className="mb-0.5 flex items-center gap-1 rounded bg-studio-panel/70 px-1 py-0.5">
                                <span className="w-3 text-center text-[8px] text-studio-muted">{index + 1}</span>
                                <span className="min-w-0 flex-1 truncate text-[8px] text-studio-text">{reference.asset_name} · {reference.role}</span>
                                <button type="button" disabled={creativeBusy || index === 0} onClick={() => movePromptReference(entry.id, index, -1)} className="rounded p-0.5 text-studio-muted hover:bg-white/10 hover:text-cyan-100 disabled:opacity-30" title="上移"><ChevronUp className="h-2.5 w-2.5" /></button>
                                <button type="button" disabled={creativeBusy || index === entry.reference_order.length - 1} onClick={() => movePromptReference(entry.id, index, 1)} className="rounded p-0.5 text-studio-muted hover:bg-white/10 hover:text-cyan-100 disabled:opacity-30" title="下移"><ChevronDown className="h-2.5 w-2.5" /></button>
                              </div>
                            )) : <p className="text-[8px] text-studio-muted">当前没有可用参考图。</p>}
                          </div>
                          <details className="rounded bg-studio-panel/60 px-1.5 py-1">
                            <summary className="cursor-pointer text-[8px] text-cyan-200">查看最终 driver_request</summary>
                            <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap font-mono text-[8px] leading-3 text-studio-muted">{JSON.stringify(entry.driver_request, null, 2)}</pre>
                          </details>
                        </article>
                      ))}
                      <button type="button" disabled={creativeBusy} onClick={() => void savePromptDraft()}
                        className="w-full rounded bg-cyan-500/20 px-2 py-1.5 text-[9px] text-cyan-100 hover:bg-cyan-500/30 disabled:opacity-40">保存镜头提示词和参考顺序</button>
                    </div>
                  )}
                </section>
              )}
              <section id="director-change-review" className="space-y-2 rounded-lg border border-orange-400/25 bg-orange-950/10 p-3">
                <div>
                  <h3 className="text-xs font-semibold text-orange-100">结构化变更审批</h3>
                  <p className="mt-1 text-[9px] leading-4 text-studio-muted">先记录 before/after，再逐项接受或拒绝；批量应用和撤销都需要确认。</p>
                </div>
                <input value={changeTitle} onChange={(event) => setChangeTitle(event.target.value)} placeholder="变更集标题"
                  className="w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                <div className="flex gap-1">
                  <select value={changeEntityType} onChange={(event) => setChangeEntityType(event.target.value as ChangeEntityType)}
                    className="w-20 rounded border border-studio-border bg-studio-bg px-1 py-1 text-[9px] text-studio-text outline-none">
                    <option value="scene">场景</option><option value="shot">镜头</option><option value="asset">资产</option><option value="timeline">时间线</option>
                  </select>
                  <input value={changeEntityId} onChange={(event) => setChangeEntityId(event.target.value)} placeholder="实体 ID"
                    className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                  <input value={changeFieldPath} onChange={(event) => setChangeFieldPath(event.target.value)} placeholder="字段路径"
                    className="w-28 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                </div>
                <div className="flex gap-1">
                  <input value={changeBefore} onChange={(event) => setChangeBefore(event.target.value)} placeholder="before JSON/文本"
                    className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                  <input value={changeAfter} onChange={(event) => setChangeAfter(event.target.value)} placeholder="after JSON/文本"
                    className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                </div>
                <div className="flex gap-1">
                  <input value={changeReason} onChange={(event) => setChangeReason(event.target.value)} placeholder="变更理由"
                    className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[9px] text-studio-text outline-none focus:border-orange-400" />
                  <button type="button" disabled={creativeBusy || !activeSession || !changeEntityId.trim()} onClick={() => void createChangeProposal()}
                    className="rounded bg-orange-500/20 px-2 py-1 text-[9px] text-orange-100 hover:bg-orange-500/30 disabled:opacity-40">提出变更</button>
                </div>
                {activeChangeSet && (
                  <div className="space-y-1.5 border-t border-orange-400/20 pt-2">
                    <div className="flex items-center gap-1">
                      <span className="min-w-0 flex-1 truncate text-[10px] font-semibold text-orange-100">{activeChangeSet.title}</span>
                      <span className="text-[8px] text-studio-muted">{activeChangeSet.status}</span>
                    </div>
                    {activeChangeSet.changes.map((change) => (
                      <article key={change.id} className="rounded border border-studio-border bg-studio-bg/60 p-1.5">
                        <div className="flex items-center gap-1">
                          <span className="min-w-0 flex-1 truncate text-[8px] text-studio-text">{change.entity_type}/{change.entity_id} · {change.field_path}</span>
                          <span className={`text-[8px] ${change.status === "accepted" ? "text-emerald-200" : change.status === "rejected" ? "text-red-200" : change.status === "applied" ? "text-cyan-200" : "text-amber-200"}`}>{change.status}</span>
                        </div>
                        <p className="mt-1 text-[8px] text-studio-muted">{change.reason || "无理由"}</p>
                        <div className="mt-1 grid grid-cols-2 gap-1">
                          <pre className="max-h-16 overflow-auto rounded bg-studio-panel/70 p-1 font-mono text-[8px] leading-3 text-red-200">before: {JSON.stringify(change.before)}</pre>
                          <pre className="max-h-16 overflow-auto rounded bg-studio-panel/70 p-1 font-mono text-[8px] leading-3 text-emerald-200">after: {JSON.stringify(change.after)}</pre>
                        </div>
                        {change.status === "pending" && <div className="mt-1 flex gap-1">
                          <button type="button" disabled={creativeBusy} onClick={() => void decideChangeProposal(change.id, "accepted")} className="rounded bg-emerald-500/15 px-1.5 py-1 text-[8px] text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-40">接受</button>
                          <button type="button" disabled={creativeBusy} onClick={() => void decideChangeProposal(change.id, "rejected")} className="rounded border border-red-400/30 px-1.5 py-1 text-[8px] text-red-200 hover:bg-red-500/15 disabled:opacity-40">拒绝</button>
                        </div>}
                      </article>
                    ))}
                    <div className="flex gap-1 pt-1">
                      <button type="button" disabled={creativeBusy || !activeChangeSet.changes.some((change) => change.status === "accepted")} onClick={() => void applyChangeProposal()}
                        className="flex-1 rounded bg-emerald-500/20 px-2 py-1.5 text-[9px] text-emerald-100 hover:bg-emerald-500/30 disabled:opacity-40">批量应用已接受</button>
                      <button type="button" disabled={creativeBusy || !activeChangeSet.changes.some((change) => change.status === "applied")} onClick={() => void undoChangeProposal()}
                        className="flex-1 rounded bg-orange-500/20 px-2 py-1.5 text-[9px] text-orange-100 hover:bg-orange-500/30 disabled:opacity-40">撤销已应用</button>
                    </div>
                  </div>
                )}
              </section>
              <div id="director-cards" className="border-t border-studio-border pt-2">
                <div className="mb-2 text-[10px] uppercase tracking-wider text-studio-muted">结构化创作卡片</div>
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
            </div>
          </aside>
        </div>
      </section>
    </div>
  );
}
