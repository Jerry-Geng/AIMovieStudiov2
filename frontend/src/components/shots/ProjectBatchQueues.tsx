"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  fetchProjectQueue,
  fetchShots,
  pauseProjectQueue,
  resumeProjectQueue,
  retryProjectQueue,
  startProjectQueue,
  type ProjectQueueSnapshot,
  type ProjectQueueState,
  type SceneQueueKind,
  type SceneResponse,
  type ShotResponse,
} from "@/lib/api";
import { getProjectFastDraftReview } from "@/lib/projectQueueReview";
import { buildStoryboardSheetRows, projectSceneReportedFailures } from "@/lib/storyboardSheet";
import { useStudioStore } from "@/lib/store";
import { StoryboardSheet } from "./StoryboardSheet";
import { Clapperboard, Image as ImageIcon, Loader2, Pause, Play, RotateCw } from "lucide-react";

const emptySnapshot: ProjectQueueSnapshot = { state: null, currentQueue: null };
const emptyShots: ShotResponse[] = [];

function orderedScenes(scenes: SceneResponse[]): SceneResponse[] {
  return scenes
    .map((scene, index) => ({ scene, index }))
    .sort((a, b) => (a.scene.sequence_order ?? 0) - (b.scene.sequence_order ?? 0) || a.index - b.index)
    .map(({ scene }) => scene);
}

function buildScenePlans(
  kind: SceneQueueKind,
  scenes: SceneResponse[],
  shots: ShotResponse[],
  resolution: "native" | "fast",
): { sceneId: string; shotIds: string[] }[] {
  return orderedScenes(scenes).flatMap((scene) => {
    const shotIds = shots
      .filter((shot) => shot.scene_id === scene.id && !shot.hidden && (kind === "frame" || !!shot.frame_image_path))
      .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0))
      .filter((shot) => {
        if (kind === "frame") return !shot.frame_image_path;
        const takes = shot.video_takes || [];
        if (resolution === "fast") return !shot.video_clip_path && takes.length === 0;
        if (takes.some((take) => take.resolution !== "fast")) return false;
        if (takes.some((take) => take.resolution === "fast")) {
          return takes.some((take) => take.resolution === "fast" && take.approved_for_final);
        }
        return !shot.video_clip_path;
      })
      .map((shot) => shot.id);
    return shotIds.length ? [{ sceneId: scene.id, shotIds }] : [];
  });
}

function shotHasReferenceImages(shot: ShotResponse): boolean {
  const recipe = shot.generation_recipe || {};
  const params = recipe.params || {};
  const linked = params.linked_reference_paths;
  const recipeRefs = recipe.reference_paths;
  return (Array.isArray(linked) && linked.length > 0)
    || (Array.isArray(recipeRefs) && recipeRefs.length > 0)
    || (Array.isArray(shot.assets) && shot.assets.length > 0);
}

function queueStatusLabel(status: ProjectQueueState["status"] | ProjectQueueState["scenes"][number]["status"]): string {
  return status === "running" ? "运行中"
    : status === "paused" ? "已暂停"
      : status === "completed" ? "已完成"
        : status === "failed" ? "有失败项"
          : "等待中";
}

export function ProjectBatchQueues({
  projectId,
  scenes,
  onOpenShot,
  storyboardOpen,
  onCloseStoryboard,
  onOpenPlan,
}: {
  projectId: string;
  scenes: SceneResponse[];
  onOpenShot: (inspector: "shot" | "camera", sceneId: string | null, shotId?: string) => void;
  storyboardOpen: boolean;
  onCloseStoryboard: () => void;
  onOpenPlan: (sceneId: string, index: number) => void;
}) {
  const {
    imageDrivers, videoDrivers,
    selectedStoryboardDriver, selectedVideoDriver, setSelectedStoryboardDriver, setSelectedVideoDriver,
  } = useStudioStore();
  const currentProjectRef = useRef(projectId);
  currentProjectRef.current = projectId;
  const shotsRequest = useRef(0);
  const queueRequest = useRef(0);
  const hydratedQueueBatchRef = useRef<Record<SceneQueueKind, string | null>>({ frame: null, video: null });
  const [shotList, setShotList] = useState({
    projectId, shots: null as ShotResponse[] | null, loading: true, error: null as string | null,
  });
  const haveProjectShots = shotList.projectId === projectId && shotList.shots !== null;
  const projectShots = (haveProjectShots ? shotList.shots : null) ?? emptyShots;
  const [queues, setQueues] = useState<Record<SceneQueueKind, ProjectQueueSnapshot>>({
    frame: emptySnapshot,
    video: emptySnapshot,
  });
  const [durationSeconds, setDurationSeconds] = useState(5);
  const [resolution, setResolution] = useState<"native" | "fast">("native");
  const [fallbackModelIds, setFallbackModelIds] = useState<Record<SceneQueueKind, string[]>>({ frame: [], video: [] });
  const [backoffSeconds, setBackoffSeconds] = useState(1);
  const [rateLimitSeconds, setRateLimitSeconds] = useState(0.25);
  const [busyKind, setBusyKind] = useState<SceneQueueKind | null>(null);
  const [errors, setErrors] = useState<Record<SceneQueueKind, string>>({ frame: "", video: "" });
  const [retryFeedback, setRetryFeedback] = useState<{ ok: boolean; detail?: string } | null>(null);

  const availableVideoDrivers = useMemo(
    () => videoDrivers.filter((driver) => driver.supported_features?.includes("image_to_video")),
    [videoDrivers],
  );
  const availableImageDrivers = useMemo(
    () => imageDrivers.filter((driver) => driver.supported_features?.some((feature) => feature === "text_to_image" || feature === "image_to_image")),
    [imageDrivers],
  );
  const selectedVideo = availableVideoDrivers.find((driver) => driver.driver_id === selectedVideoDriver) || availableVideoDrivers[0];
  const resolutionTiers = selectedVideo?.resolution_tiers?.length ? selectedVideo.resolution_tiers : ["native"];
  const activeResolution: "native" | "fast" = resolutionTiers.includes(resolution) ? resolution : "native";
  const frameModelId = selectedStoryboardDriver || imageDrivers[0]?.driver_id || "";
  const fallbackDrivers = (kind: SceneQueueKind) => {
    const primary = kind === "frame" ? frameModelId : selectedVideo?.driver_id;
    const drivers = kind === "frame" ? availableImageDrivers : availableVideoDrivers;
    const referencesRequired = kind === "frame" && projectShots.some(shotHasReferenceImages);
    return drivers.filter((driver) => driver.driver_id !== primary && (
      !referencesRequired || driver.supported_features?.includes("image_to_image")
    ));
  };
  const ordered = useMemo(() => orderedScenes(scenes.filter((scene) => scene.project_id === projectId)), [scenes, projectId]);
  const framePlans = useMemo(
    () => buildScenePlans("frame", ordered, projectShots, "native"),
    [ordered, projectShots],
  );
  const videoPlans = useMemo(
    () => buildScenePlans("video", ordered, projectShots, activeResolution),
    [ordered, projectShots, activeResolution],
  );
  const fastDraftReview = useMemo(
    () => getProjectFastDraftReview(ordered, projectShots),
    [ordered, projectShots],
  );
  const storyboardRows = useMemo(
    () => storyboardOpen && haveProjectShots ? buildStoryboardSheetRows(projectId, ordered, projectShots, queues) : [],
    [storyboardOpen, haveProjectShots, projectId, ordered, projectShots, queues],
  );

  useEffect(() => {
    if (!projectShots.some(shotHasReferenceImages)) return;
    const selected = imageDrivers.find((driver) => driver.driver_id === selectedStoryboardDriver);
    if (selected?.supported_features?.includes("image_to_image")) return;
    const preferred = imageDrivers.find((driver) => (
      driver.driver_id === "qwen_image_edit" && driver.supported_features?.includes("image_to_image")
    ));
    if (preferred && preferred.driver_id !== selectedStoryboardDriver) {
      setSelectedStoryboardDriver(preferred.driver_id);
    }
  }, [imageDrivers, projectShots, selectedStoryboardDriver, setSelectedStoryboardDriver]);

  const refreshShots = useCallback(async () => {
    const request = ++shotsRequest.current;
    setShotList((previous) => previous.projectId === projectId
      ? { ...previous, loading: true }
      : { projectId, shots: null, loading: true, error: null });
    try {
      const fresh = await fetchShots(projectId);
      if (!Array.isArray(fresh)) throw new Error("Invalid shot list");
      if (request === shotsRequest.current) {
        setShotList({ projectId, shots: fresh, loading: false, error: null });
      }
      return fresh;
    } catch (error) {
      if (request === shotsRequest.current) setShotList((previous) => ({
        ...previous,
        loading: false,
        error: error instanceof Error ? error.message : "Request failed",
      }));
      throw error;
    }
  }, [projectId]);

  const refreshQueues = useCallback(async () => {
    const request = ++queueRequest.current;
    const [frameResult, videoResult] = await Promise.allSettled([
      fetchProjectQueue(projectId, "frame"),
      fetchProjectQueue(projectId, "video"),
    ]);
    if (currentProjectRef.current !== projectId || request !== queueRequest.current) return;
    setQueues((current) => ({
      frame: frameResult.status === "fulfilled" ? frameResult.value : current.frame,
      video: videoResult.status === "fulfilled" ? videoResult.value : current.video,
    }));
  }, [projectId]);

  useEffect(() => {
    (Object.keys(queues) as SceneQueueKind[]).forEach((kind) => {
      const state = queues[kind].state;
      if (!state || state.projectId !== projectId || hydratedQueueBatchRef.current[kind] === state.batchId) return;
      hydratedQueueBatchRef.current[kind] = state.batchId;
      setFallbackModelIds((current) => ({
        ...current,
        [kind]: (state.modelCandidates || []).filter((modelId) => modelId !== state.modelId),
      }));
      setBackoffSeconds(state.retryPolicy?.backoffSeconds ?? 1);
      setRateLimitSeconds(state.rateLimitSeconds ?? 0.25);
      if (kind === "video") {
        setDurationSeconds(state.durationSeconds || 5);
        if (state.resolution) setResolution(state.resolution);
        if (state.modelId) setSelectedVideoDriver(state.modelId);
      }
    });
  }, [projectId, queues, setSelectedVideoDriver]);

  useEffect(() => {
    const pollShots = () => { void refreshShots().catch(() => {}); };
    pollShots();
    void refreshQueues();
    const timer = window.setInterval(() => { void refreshQueues(); }, 2500);
    const shotTimer = window.setInterval(pollShots, 10000);
    return () => {
      shotsRequest.current++;
      queueRequest.current++;
      window.clearInterval(timer);
      window.clearInterval(shotTimer);
    };
  }, [projectId, refreshQueues, refreshShots]);

  const queueBusy = (kind: SceneQueueKind) => {
    const queue = queues[kind].state;
    const status = queue?.projectId === projectId ? queue.status : null;
    return status === "running" || status === "paused";
  };
  const anyQueueActive = queueBusy("frame") || queueBusy("video");
  const canRetryShot = (kind: SceneQueueKind) => {
    const queue = queues[kind].state;
    return busyKind === null && !anyQueueActive && queue?.projectId === projectId
      && (queue.status === "failed" || queue.status === "completed");
  };
  const setQueueSnapshot = (kind: SceneQueueKind, snapshot: ProjectQueueSnapshot) => {
    if (currentProjectRef.current !== projectId) return;
    queueRequest.current++;
    setQueues((current) => ({ ...current, [kind]: snapshot }));
  };

  const runQueue = async (kind: SceneQueueKind) => {
    if (busyKind || anyQueueActive) return;
    setBusyKind(kind);
    setErrors((current) => ({ ...current, [kind]: "" }));
    try {
      const freshShots = await refreshShots();
      const plans = buildScenePlans(kind, ordered, freshShots, kind === "video" ? activeResolution : "native");
      if (plans.length === 0) {
        throw new Error(kind === "frame" ? "全剧没有缺失的分镜帧" : "全剧没有待生成的视频镜头");
      }
      if (kind === "frame") {
        if (!frameModelId) throw new Error("尚未选择分镜图模型");
        const plannedShotIds = new Set(plans.flatMap((plan) => plan.shotIds));
        const referencesRequired = freshShots.some((shot) => plannedShotIds.has(shot.id) && shotHasReferenceImages(shot));
        const selectedImage = imageDrivers.find((driver) => driver.driver_id === frameModelId);
        if (referencesRequired && !selectedImage?.supported_features?.includes("image_to_image")) {
          throw new Error("当前待生成镜头包含参考图，但所选模型不支持参考图。请使用 Qwen Image Edit (ComfyUI) 或先移除镜头参考素材。");
        }
        setQueueSnapshot(kind, await startProjectQueue(projectId, kind, {
          modelId: frameModelId,
          fallbackModelIds: fallbackModelIds.frame.filter((modelId) => modelId !== frameModelId),
          retryPolicy: {
            maxAttempts: Math.max(1, 1 + fallbackModelIds.frame.length),
            backoffSeconds,
            maxBackoffSeconds: Math.max(backoffSeconds, backoffSeconds * 4),
          },
          rateLimitSeconds,
          scenes: plans,
        }));
      } else {
        if (!selectedVideo) throw new Error("尚未配置支持图生视频的模型");
        const duration = Math.min(durationSeconds, selectedVideo.max_duration_seconds || durationSeconds);
        setQueueSnapshot(kind, await startProjectQueue(projectId, kind, {
          modelId: selectedVideo.driver_id,
          fallbackModelIds: fallbackModelIds.video.filter((modelId) => modelId !== selectedVideo.driver_id),
          retryPolicy: {
            maxAttempts: Math.max(1, 1 + fallbackModelIds.video.length),
            backoffSeconds,
            maxBackoffSeconds: Math.max(backoffSeconds, backoffSeconds * 4),
          },
          rateLimitSeconds,
          durationSeconds: duration,
          resolution: activeResolution,
          scenes: plans,
        }));
      }
      void refreshQueues();
    } catch (error) {
      setErrors((current) => ({
        ...current,
        [kind]: error instanceof Error ? error.message : "无法启动全剧队列",
      }));
    } finally {
      setBusyKind(null);
    }
  };

  const controlQueue = async (
    kind: SceneQueueKind, action: "pause" | "resume" | "retry",
    target?: { sceneId: string; shotId: string },
  ) => {
    if (busyKind || (target && !canRetryShot(kind))) return;
    setBusyKind(kind);
    setErrors((current) => ({ ...current, [kind]: "" }));
    if (target) setRetryFeedback(null);
    try {
      const snapshot = action === "pause" ? await pauseProjectQueue(projectId, kind)
        : action === "resume" ? await resumeProjectQueue(projectId, kind)
          : await retryProjectQueue(projectId, kind, target);
      setQueueSnapshot(kind, snapshot);
      if (target && currentProjectRef.current === projectId) setRetryFeedback({ ok: true });
      void refreshQueues();
    } catch (error) {
      const detail = error instanceof Error ? error.message : "队列操作失败";
      setErrors((current) => ({
        ...current,
        [kind]: detail,
      }));
      if (target && currentProjectRef.current === projectId) setRetryFeedback({ ok: false, detail });
    } finally {
      setBusyKind(null);
    }
  };

  const renderQueue = (kind: SceneQueueKind, title: string, icon: ReactNode) => {
    const snapshot = queues[kind].state?.projectId === projectId ? queues[kind] : emptySnapshot;
    const queue = snapshot.state;
    const activeQueue = snapshot.currentQueue;
    const plans = kind === "frame" ? framePlans : videoPlans;
    const totalShots = queue
      ? queue.scenes.reduce((sum, item) => sum + item.shotIds.length, 0)
      : plans.reduce((sum, item) => sum + item.shotIds.length, 0);
    const completed = queue
      ? queue.scenes.reduce((sum, item) => sum + item.completedShotIds.length, 0)
        + (activeQueue?.completedShotIds.length || 0)
      : 0;
    const failed = queue
      ? new Set([
        ...queue.scenes.flatMap(projectSceneReportedFailures), ...(activeQueue?.failedShots ?? []),
      ].map((item) => item.shotId)).size
      : 0;
    const progress = totalShots ? Math.round(((completed + failed) / totalShots) * 100) : 0;
    const currentSceneName = ordered.find((scene) => scene.id === queue?.currentSceneId)?.name || queue?.currentSceneId;
    const canRetry = queue?.status === "failed" && queue.failedSceneIds.length > 0;
    const hasActiveQueue = anyQueueActive;
    const disabled = busyKind !== null || hasActiveQueue;
    const queueFallbackDrivers = fallbackDrivers(kind);
    const referencesRequired = kind === "frame" && projectShots.some(shotHasReferenceImages);
    const selectedFrameDriver = imageDrivers.find((driver) => driver.driver_id === frameModelId);
    const frameCanUseReferences = !referencesRequired || Boolean(selectedFrameDriver?.supported_features?.includes("image_to_image"));
    const compatibleFrameDriver = imageDrivers.find((driver) => (
      driver.driver_id === "qwen_image_edit" && driver.supported_features?.includes("image_to_image")
    )) || imageDrivers.find((driver) => driver.supported_features?.includes("image_to_image"));
    return (
      <section className="rounded-xl border border-studio-border bg-studio-panel/50 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-studio-text">
            {icon}{title}
          </div>
          {kind === "video" && (
            <>
              <label className="ml-auto flex items-center gap-1 text-[10px] text-studio-muted">
                模型
                <select
                  value={selectedVideo?.driver_id || ""}
                  onChange={(event) => {
                    setSelectedVideoDriver(event.target.value);
                    setFallbackModelIds((current) => ({
                      ...current,
                      video: current.video.filter((modelId) => modelId !== event.target.value),
                    }));
                  }}
                  disabled={hasActiveQueue || busyKind !== null || availableVideoDrivers.length === 0}
                  className="max-w-40 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text"
                >
                  {availableVideoDrivers.map((driver) => (
                    <option key={driver.driver_id} value={driver.driver_id}>{driver.display_name}</option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1 text-[10px] text-studio-muted">
                时长
                <input
                  type="number"
                  min="1"
                  max={selectedVideo?.max_duration_seconds || 30}
                  step="0.5"
                  value={durationSeconds}
                  onChange={(event) => setDurationSeconds(Math.max(1, Number(event.target.value) || 1))}
                  disabled={hasActiveQueue || busyKind !== null}
                  className="w-14 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text"
                />
                秒
              </label>
              {resolutionTiers.length > 1 && (
                <label className="flex items-center gap-1 text-[10px] text-studio-muted">
                  档位
                  <select
                    value={activeResolution}
                    onChange={(event) => setResolution(event.target.value as "native" | "fast")}
                    disabled={hasActiveQueue || busyKind !== null}
                    className="rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text"
                  >
                    {resolutionTiers.map((tier: string) => (
                      <option key={tier} value={tier}>{tier === "fast" ? "快速草稿" : "原生档"}</option>
                    ))}
                  </select>
                </label>
              )}
            </>
          )}
          {queueFallbackDrivers.length > 0 && (
            <label className={kind === "frame" ? "ml-auto flex items-center gap-1 text-[10px] text-studio-muted" : "flex items-center gap-1 text-[10px] text-studio-muted"}>
              备用模型
              <select
                multiple
                value={fallbackModelIds[kind]}
                onChange={(event) => setFallbackModelIds((current) => ({
                  ...current,
                  [kind]: Array.from(event.target.selectedOptions, (option) => option.value),
                }))}
                disabled={hasActiveQueue || busyKind !== null}
                className="h-8 max-w-40 rounded border border-studio-border bg-studio-bg px-1 py-0.5 text-[10px] text-studio-text disabled:opacity-50"
                title="按选择顺序作为失败后的候选模型"
              >
                {queueFallbackDrivers.map((driver) => (
                  <option key={driver.driver_id} value={driver.driver_id}>{driver.display_name}</option>
                ))}
              </select>
            </label>
          )}
          <label className="flex items-center gap-1 text-[10px] text-studio-muted">
            退避
            <input
              type="number"
              min="0"
              max="60"
              step="0.5"
              value={backoffSeconds}
              onChange={(event) => setBackoffSeconds(Math.max(0, Math.min(60, event.target.valueAsNumber || 0)))}
              disabled={hasActiveQueue || busyKind !== null}
              className="w-14 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text"
              title="失败后切换/重试前等待秒数"
            />
            秒
          </label>
          <label className="flex items-center gap-1 text-[10px] text-studio-muted">
            间隔
            <input
              type="number"
              min="0"
              max="60"
              step="0.1"
              value={rateLimitSeconds}
              onChange={(event) => setRateLimitSeconds(Math.max(0, Math.min(60, event.target.valueAsNumber || 0)))}
              disabled={hasActiveQueue || busyKind !== null}
              className="w-14 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text"
              title="同一生成设备两次提交之间的最小间隔"
            />
            秒
          </label>
          <button
            type="button"
            data-guide={kind === "video" ? "generate-video" : undefined}
            onClick={() => { void runQueue(kind); }}
            disabled={disabled || (kind === "frame" ? !frameModelId || framePlans.length === 0 || !frameCanUseReferences : !selectedVideo || videoPlans.length === 0)}
            className="rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
            title={kind === "frame" ? "按场次与镜头顺序批量生成缺失分镜帧" : "按场次与镜头顺序批量生成待处理视频"}
          >
            {busyKind === kind ? <Loader2 className="mr-1 inline h-3.5 w-3.5 animate-spin" /> : icon}
            {kind === "frame" ? `全剧生成缺失分镜（${plans.reduce((sum, item) => sum + item.shotIds.length, 0)}）` : `全剧生成视频（${plans.reduce((sum, item) => sum + item.shotIds.length, 0)}）`}
          </button>
          {queue?.status === "running" && (
            <button type="button" onClick={() => { void controlQueue(kind, "pause"); }} disabled={busyKind !== null} className="rounded-lg border border-studio-border px-2.5 py-1.5 text-xs text-studio-muted disabled:opacity-50">
              <Pause className="mr-1 inline h-3 w-3" />暂停
            </button>
          )}
          {queue?.status === "paused" && (
            <button type="button" onClick={() => { void controlQueue(kind, "resume"); }} disabled={busyKind !== null} className="rounded-lg border border-studio-accent/50 px-2.5 py-1.5 text-xs text-studio-accent disabled:opacity-50">
              <Play className="mr-1 inline h-3 w-3" />继续
            </button>
          )}
          {canRetry && (
            <button type="button" onClick={() => { void controlQueue(kind, "retry"); }} disabled={busyKind !== null} className="rounded-lg border border-studio-danger/40 px-2.5 py-1.5 text-xs text-studio-danger disabled:opacity-50">
              <RotateCw className="mr-1 inline h-3 w-3" />重试全剧失败项（{queue.failedSceneIds.length} 场）
            </button>
          )}
          {queue && <span className="ml-auto text-[10px] text-studio-muted">{queueStatusLabel(queue.status)}</span>}
        </div>
        {queue && (
          <div className="mt-2">
            <div className="flex justify-between text-[10px] text-studio-muted">
              <span>{completed} 完成 · {failed} 失败 · 共 {totalShots} 个镜头</span>
              {queue.currentSceneId && (
                <span>当前：{currentSceneName} {activeQueue?.activeShotId ? `· ${activeQueue.activeShotId}` : ""}{activeQueue?.activeModelId ? ` · ${activeQueue.activeModelId}` : ""}</span>
              )}
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-studio-bg">
              <div className="h-full rounded-full bg-studio-accent transition-all" style={{ width: progress + "%" }} />
            </div>
            {queue.failureSummary && queue.failureSummary.attempts > totalShots && (
              <p className="mt-1 text-[10px] text-studio-muted">
                已重试 {queue.failureSummary.retriedShots} 镜 · 备用模型接管 {queue.failureSummary.fallbackShots} 镜
              </p>
            )}
            <details className="mt-2">
              <summary className="cursor-pointer text-[10px] text-studio-muted">
                场次进度（{queue.completedSceneIds.length} 完成 · {queue.failedSceneIds.length} 失败 · 共 {queue.scenes.length} 场）
              </summary>
              <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto text-[10px] text-studio-muted">
                {queue.scenes.map((item) => (
                  <li key={item.sceneId} className="space-y-1">
                    <div className="flex justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenShot("shot", item.sceneId)}
                        className="truncate text-left hover:text-studio-accent"
                        title="打开此场次"
                      >
                        {ordered.find((scene) => scene.id === item.sceneId)?.name || item.sceneId}
                      </button>
                      <span className={item.status === "failed" ? "text-studio-danger" : ""}>{queueStatusLabel(item.status)}</span>
                    </div>
                    {item.errorMessage && <p className="text-studio-danger">{item.errorMessage}</p>}
                    {projectSceneReportedFailures(item).length > 0 && (
                      <ul className="ml-2 space-y-0.5 border-l border-studio-danger/30 pl-2">
                        {projectSceneReportedFailures(item).map((failure) => (
                          <li key={failure.shotId} className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => onOpenShot(kind === "video" ? "camera" : "shot", item.sceneId, failure.shotId)}
                              className="min-w-0 flex-1 truncate text-left text-studio-danger hover:underline"
                              title={failure.name + ": " + failure.error}
                            >
                              {failure.name}: {failure.error}
                            </button>
                            <button
                              type="button"
                              onClick={() => { void controlQueue(kind, "retry", { sceneId: item.sceneId, shotId: failure.shotId }); }}
                              disabled={!canRetryShot(kind)}
                              className="shrink-0 text-studio-accent hover:underline disabled:opacity-40"
                              title="仅重试此镜头，沿用原批次设置"
                            >
                              只重试
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          </div>
        )}
        {kind === "frame" && referencesRequired && !frameCanUseReferences && (
          <div data-guide="queue-reference-help" role="alert" className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[10px] leading-4 text-amber-200">
            <p className="font-medium">这批镜头包含参考图，当前模型不能读取参考图。</p>
            <p className="mt-0.5 text-amber-200/80">请使用带 Img2Img 能力的模型；否则会出现“supports 0 reference images”的 400 错误。</p>
            {compatibleFrameDriver && (
              <button
                type="button"
                onClick={() => setSelectedStoryboardDriver(compatibleFrameDriver.driver_id)}
                className="mt-1.5 rounded border border-amber-300/40 px-2 py-1 font-medium text-amber-100 hover:bg-amber-300/10"
              >
                切换到 {compatibleFrameDriver.display_name}
              </button>
            )}
          </div>
        )}
        {errors[kind] && (
          <div data-guide="queue-error-help" role="alert" className="mt-2 rounded-lg border border-studio-danger/30 bg-studio-danger/10 px-2.5 py-2 text-[10px] leading-4 text-studio-danger">
            <p>{errors[kind]}</p>
            {kind === "frame" && referencesRequired && (
              <p className="mt-1 text-studio-danger/80">排查顺序：确认镜头参考素材存在 → 选择 Img2Img 模型 → 再重试；不要反复提交同一个不兼容模型。</p>
            )}
          </div>
        )}
      </section>
    );
  };

  return (
    <div className="mb-4 space-y-3">
      {storyboardOpen && (
        <StoryboardSheet
          key={projectId}
          rows={storyboardRows}
          scenes={ordered}
          loading={shotList.projectId !== projectId || shotList.loading}
          error={shotList.projectId === projectId ? shotList.error : null}
          onRefresh={() => { void refreshShots().catch(() => {}); void refreshQueues(); }}
          onClose={onCloseStoryboard}
          retryFeedback={retryFeedback}
          canRetry={canRetryShot}
          onRetry={(kind, sceneId, shotId) => { void controlQueue(kind, "retry", { sceneId, shotId }); }}
          onOpenShot={(shot, inspector) => {
            onCloseStoryboard();
            onOpenShot(inspector, shot.scene_id, shot.id);
          }}
          onOpenPlan={(sceneId, index) => {
            onCloseStoryboard();
            onOpenPlan(sceneId, index);
          }}
        />
      )}
      {(fastDraftReview.pendingShots.length > 0 || fastDraftReview.readyForNativeCount > 0) && (
        <section className="rounded-xl border border-studio-border bg-studio-panel/50 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-medium text-studio-text">全剧快速草稿审核</h3>
            <span className="text-[10px] text-studio-muted">
              {fastDraftReview.pendingShots.length} 镜待审 · {fastDraftReview.readyForNativeCount} 镜可升原生档
            </span>
          </div>
          {fastDraftReview.pendingShots.length > 0 && (
            <ul className="mt-2 max-h-36 space-y-1 overflow-y-auto">
              {fastDraftReview.pendingShots.map((item) => (
                <li key={item.shotId}>
                  <button
                    type="button"
                    onClick={() => onOpenShot("camera", item.sceneId, item.shotId)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-[10px] text-studio-muted hover:bg-studio-bg hover:text-studio-text"
                    title="打开相机工作台审核此镜头的快速草稿"
                  >
                    <span className="min-w-0 truncate">{item.sceneName} · {item.shotName}</span>
                    <span className="shrink-0 text-studio-accent">{item.pendingTakeCount} 个待审</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      <div className="grid gap-3 xl:grid-cols-2">
        {renderQueue("frame", "全剧分镜帧队列", <ImageIcon className="h-3.5 w-3.5" />)}
        {renderQueue("video", "全剧视频队列", <Clapperboard className="h-3.5 w-3.5" />)}
      </div>
    </div>
  );
}
