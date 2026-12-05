"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchSceneQueue,
  fetchShots,
  pauseSceneQueue,
  resumeSceneQueue,
  retrySceneQueue,
  saveSceneQueue,
  startSceneQueue,
  type ShotResponse,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { ModelSelector } from "../shared/ModelSelector";
import { ResourceEstimatePanel } from "../shared/ResourceEstimatePanel";

type ResolutionTier = "native" | "fast";
type FailedShot = { shotId: string; name: string; error: string };
type QueueState = {
  version: 1;
  projectId: string;
  sceneId: string;
  modelId: string;
  modelCandidates?: string[];
  originalModelId?: string;
  retryPolicy?: { maxAttempts: number; backoffSeconds: number; maxBackoffSeconds: number };
  rateLimitSeconds?: number;
  durationSeconds: number;
  resolution: ResolutionTier;
  shotIds: string[];
  completedShotIds: string[];
  failedShots: FailedShot[];
  activeShotId?: string;
  activeJobId?: string;
  activeTakeId?: string;
  activeModelId?: string;
  failureSummary?: {
    attempts: number;
    retriedShots: number;
    fallbackShots: number;
  };
  status: "running" | "paused" | "completed" | "failed";
  updatedAt: string;
};

function readQueue(key: string): QueueState | null {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw) as QueueState;
    if (value.version !== 1 || !Array.isArray(value.shotIds) || !Array.isArray(value.completedShotIds) || !Array.isArray(value.failedShots)) return null;
    return { ...value, resolution: value.resolution === "fast" ? "fast" : "native" };
  } catch {
    return null;
  }
}

function storeQueueLocally(key: string, state: QueueState): void {
  try { window.localStorage.setItem(key, JSON.stringify(state)); } catch { /* server remains the source of truth */ }
}

export function SceneVideoQueue({
  projectId,
  sceneId,
  shots,
}: {
  projectId: string;
  sceneId: string;
  shots: ShotResponse[];
}) {
  const key = useMemo(
    () => "ai-movie-studio:video-queue:v1:" + projectId + ":" + sceneId,
    [projectId, sceneId],
  );
  const { videoDrivers, selectedVideoDriver, setSelectedVideoDriver } = useStudioStore();
  const availableDrivers = useMemo(() => videoDrivers.filter((driver) => driver.supported_features?.includes("image_to_video")), [videoDrivers]);
  const selectedDriver = availableDrivers.find((driver) => driver.driver_id === selectedVideoDriver) || availableDrivers[0];
  const fallbackDrivers = availableDrivers.filter((driver) => driver.driver_id !== selectedDriver?.driver_id);
  const [durationSeconds, setDurationSeconds] = useState(5);
  const [resolutionTier, setResolutionTier] = useState<ResolutionTier>("native");
  const [fallbackModelIds, setFallbackModelIds] = useState<string[]>([]);
  const [backoffSeconds, setBackoffSeconds] = useState(1);
  const [rateLimitSeconds, setRateLimitSeconds] = useState(0.25);
  const [queue, setQueue] = useState<QueueState | null>(null);
  const mounted = useRef(false);
  const refreshShots = useCallback(async () => {
    const fresh = await fetchShots(projectId, sceneId);
    if (mounted.current) useStudioStore.getState().setShots(fresh);
    return fresh;
  }, [projectId, sceneId]);

  const [controlBusy, setControlBusy] = useState(false);
  const [controlError, setControlError] = useState("");
  const controlRequestRef = useRef(false);
  const completedSignatureRef = useRef<string | null>(null);
  const queueSettingsHydratedRef = useRef(false);

  useEffect(() => {
    queueSettingsHydratedRef.current = false;
    mounted.current = true;
    let cancelled = false;
    let migrationAttempted = false;
    const refresh = async () => {
      let serverState: QueueState | null = null;
      try {
        const value = await fetchSceneQueue(projectId, sceneId, "video");
        serverState = value ? { ...(value as QueueState), resolution: (value as QueueState).resolution === "fast" ? "fast" : "native" } : null;
      } catch (error) {
        if (!cancelled) console.warn("Could not load the server scene video queue:", error);
      }
      if (cancelled || !mounted.current || controlRequestRef.current) return;

      if (!serverState && !migrationAttempted) {
        migrationAttempted = true;
        const legacy = readQueue(key);
        if (legacy) {
          try {
            serverState = legacy.status === "running"
              ? await startSceneQueue(projectId, sceneId, "video", legacy) as QueueState
              : await saveSceneQueue(projectId, sceneId, "video", legacy) as QueueState;
          } catch (error) {
            console.warn("Could not migrate the local scene video queue:", error);
            serverState = legacy;
          }
        }
      }
      if (cancelled || !mounted.current || controlRequestRef.current) return;
      if (serverState) {
        storeQueueLocally(key, serverState);
        setQueue((current) => current?.updatedAt === serverState!.updatedAt ? current : serverState);
        if (!queueSettingsHydratedRef.current) {
          queueSettingsHydratedRef.current = true;
          setDurationSeconds(serverState.durationSeconds || 5);
          const queueDriver = availableDrivers.find((driver) => driver.driver_id === serverState!.modelId);
          if (queueDriver) setSelectedVideoDriver(queueDriver.driver_id);
          setResolutionTier(serverState.resolution);
          setFallbackModelIds((serverState.modelCandidates || []).filter((modelId) => modelId !== serverState!.modelId));
          setBackoffSeconds(serverState.retryPolicy?.backoffSeconds ?? 1);
          setRateLimitSeconds(serverState.rateLimitSeconds ?? 0.25);
        }
        const completedSignature = serverState.completedShotIds.join("|");
        if (completedSignatureRef.current === null) completedSignatureRef.current = completedSignature;
        else if (completedSignatureRef.current !== completedSignature) {
          completedSignatureRef.current = completedSignature;
          void refreshShots();
        }
      } else {
        setQueue(readQueue(key));
      }
    };
    void refresh();
    const timer = setInterval(() => { void refresh(); }, 2500);
    return () => {
      cancelled = true;
      mounted.current = false;
      clearInterval(timer);
    };
  }, [key, projectId, sceneId, refreshShots, availableDrivers, setSelectedVideoDriver]);

  const applyServerState = (value: Record<string, any>) => {
    const next: QueueState = { ...(value as QueueState), resolution: (value as QueueState).resolution === "fast" ? "fast" : "native" };
    storeQueueLocally(key, next);
    setQueue(next);
  };
  const withControl = (action: () => Promise<Record<string, any>>) => {
    if (controlRequestRef.current) return;
    controlRequestRef.current = true;
    setControlBusy(true);
    setControlError("");
    void action().then(applyServerState).catch((error) => {
      setControlError(error instanceof Error ? error.message : "队列操作失败");
    }).finally(() => {
      controlRequestRef.current = false;
      setControlBusy(false);
    });
  };

  const completedCount = queue?.completedShotIds.length || 0;
  const failedCount = queue?.failedShots.length || 0;
  const progress = queue?.shotIds.length
    ? Math.min(100, Math.round(((completedCount + failedCount) / queue.shotIds.length) * 100))
    : 0;
  const activeShotName = shots.find((shot) => shot.id === queue?.activeShotId)?.name || queue?.activeShotId;
  const queueBusy = queue?.status === "running" || queue?.status === "paused" || (!!queue?.activeShotId && !!queue.activeJobId);
  const maxDuration = selectedDriver?.max_duration_seconds || 15;
  const resolutionTiers = selectedDriver?.resolution_tiers?.length ? selectedDriver.resolution_tiers : ["native"];
  const activeResolutionTier: ResolutionTier = resolutionTiers.includes(resolutionTier) ? resolutionTier : "native";
  const pendingShots = shots.filter((shot) => {
    if (shot.hidden || !shot.frame_image_path) return false;
    const takes = shot.video_takes || [];
    const hasNativeTake = takes.some((take) => take.resolution !== "fast");
    if (activeResolutionTier === "fast") return !shot.video_clip_path && takes.length === 0;
    if (hasNativeTake) return false;
    const hasFastTake = takes.some((take) => take.resolution === "fast");
    if (hasFastTake) return takes.some((take) => take.resolution === "fast" && take.approved_for_final);
    return !shot.video_clip_path;
  });

  const startQueue = (shotIds: string[]) => {
    if (!shotIds.length || !selectedDriver || controlBusy) return;
    const next: QueueState = {
      version: 1,
      projectId,
      sceneId,
      modelId: selectedDriver.driver_id,
      modelCandidates: [selectedDriver.driver_id, ...fallbackModelIds.filter((modelId) => modelId !== selectedDriver.driver_id)],
      originalModelId: selectedDriver.driver_id,
      retryPolicy: {
        maxAttempts: Math.max(1, 1 + fallbackModelIds.length),
        backoffSeconds,
        maxBackoffSeconds: Math.max(backoffSeconds, backoffSeconds * 4),
      },
      rateLimitSeconds,
      durationSeconds: Math.min(durationSeconds, selectedDriver.max_duration_seconds || durationSeconds),
      resolution: activeResolutionTier,
      shotIds,
      completedShotIds: [],
      failedShots: [],
      status: "running",
      updatedAt: new Date().toISOString(),
    };
    withControl(() => startSceneQueue(projectId, sceneId, "video", next));
  };

  const startMissing = () => {
    const shotIds = pendingShots
      .slice()
      .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0))
      .map((shot) => shot.id);
    startQueue(shotIds);
  };
  const pause = () => withControl(() => pauseSceneQueue(projectId, sceneId, "video"));
  const resume = () => withControl(() => resumeSceneQueue(projectId, sceneId, "video"));
  const retryFailed = () => {
    if (!queue || failedCount === 0 || controlBusy) return;
    withControl(() => retrySceneQueue(projectId, sceneId, "video", {
      modelId: selectedDriver?.driver_id || queue.modelId,
      fallbackModelIds: fallbackModelIds.filter((modelId) => modelId !== (selectedDriver?.driver_id || queue.modelId)),
      retryPolicy: {
        maxAttempts: Math.max(1, 1 + fallbackModelIds.length),
        backoffSeconds,
        maxBackoffSeconds: Math.max(backoffSeconds, backoffSeconds * 4),
      },
      rateLimitSeconds,
      durationSeconds,
      resolution: activeResolutionTier,
    }));
  };
  const retryFailedShot = (shotId: string) => {
    if (
      !queue
      || queueBusy
      || controlBusy
      || !queue.failedShots.some((item) => item.shotId === shotId)
    ) return;
    withControl(() => retrySceneQueue(projectId, sceneId, "video", {
      modelId: selectedDriver?.driver_id || queue.modelId,
      fallbackModelIds: fallbackModelIds.filter((modelId) => modelId !== (selectedDriver?.driver_id || queue.modelId)),
      retryPolicy: {
        maxAttempts: Math.max(1, 1 + fallbackModelIds.length),
        backoffSeconds,
        maxBackoffSeconds: Math.max(backoffSeconds, backoffSeconds * 4),
      },
      rateLimitSeconds,
      durationSeconds,
      resolution: activeResolutionTier,
      shotIds: [shotId],
    }));
  };

  const statusText = queue?.status === "running"
    ? "视频队列运行中"
    : queue?.status === "paused"
      ? "已暂停"
      : queue?.status === "failed"
        ? "已结束，存在失败镜头"
        : queue?.status === "completed"
          ? "队列完成"
          : "按分镜顺序为当前场景生成视频";

  return (
    <section className="mb-4 rounded-xl border border-studio-border bg-studio-panel/50 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium text-studio-text">场景视频队列</span>
        <label className="flex items-center gap-1 text-[10px] text-studio-muted">
          模型
          <div className="max-w-44 min-w-32">
            <ModelSelector
              drivers={availableDrivers}
              value={selectedDriver?.driver_id || ""}
              onChange={(value) => {
                const nextDriver = availableDrivers.find((driver) => driver.driver_id === value);
                setSelectedVideoDriver(value);
                setFallbackModelIds((current) => current.filter((modelId) => modelId !== value));
                setResolutionTier((current) => nextDriver?.resolution_tiers?.includes(current) ? current : "native");
              }}
              requirements={{ minDurationSeconds: durationSeconds }}
              compact
              disabled={queueBusy || controlBusy || availableDrivers.length === 0}
            />
          </div>
        </label>
        {resolutionTiers.length > 1 && (
          <label className="flex items-center gap-1 text-[10px] text-studio-muted">
            分辨率
            <select
              value={activeResolutionTier}
              onChange={(event) => setResolutionTier(event.target.value as ResolutionTier)}
              disabled={queueBusy || controlBusy}
              className="rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
            >
              {resolutionTiers.map((tier) => (
                <option key={tier} value={tier}>{tier === "fast" ? "快速草稿" : "原生"}</option>
              ))}
            </select>
          </label>
        )}
        <label className="flex items-center gap-1 text-[10px] text-studio-muted">
          时长
          <input
            type="number"
            min="1"
            max={maxDuration}
            step="0.5"
            value={durationSeconds}
            onChange={(event) => {
              const value = event.target.valueAsNumber;
              if (Number.isFinite(value)) setDurationSeconds(Math.max(1, Math.min(maxDuration, value)));
            }}
            disabled={queueBusy || controlBusy}
            className="w-16 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
          />
          秒
        </label>
        {fallbackDrivers.length > 0 && (
          <label className="flex items-center gap-1 text-[10px] text-studio-muted">
            备用模型
            <select
              multiple
              value={fallbackModelIds}
              onChange={(event) => setFallbackModelIds(Array.from(event.target.selectedOptions, (option) => option.value))}
              disabled={queueBusy || controlBusy}
              className="h-8 max-w-40 rounded border border-studio-border bg-studio-bg px-1 py-0.5 text-[10px] text-studio-text disabled:opacity-50"
              title="按选择顺序作为失败后的候选模型"
            >
              {fallbackDrivers.map((driver) => (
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
            disabled={queueBusy || controlBusy}
            className="w-14 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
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
            disabled={queueBusy || controlBusy}
            className="w-14 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
            title="同一生成设备两次提交之间的最小间隔"
          />
          秒
        </label>
        <button
          type="button"
          onClick={startMissing}
          disabled={pendingShots.length === 0 || queueBusy || controlBusy || !selectedDriver}
          className="rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
        >
          {activeResolutionTier === "fast" ? "批量生成快速草稿" : "批量渲染原生档"}（{pendingShots.length}）
        </button>
        {queue?.status === "running" && (
          <button type="button" onClick={pause} disabled={controlBusy} className="rounded-lg border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:text-studio-text">
            当前镜头完成后暂停
          </button>
        )}
        {queue?.status === "paused" && (
          <button type="button" onClick={resume} disabled={controlBusy} className="rounded-lg border border-studio-accent/50 px-3 py-1.5 text-xs text-studio-accent hover:bg-studio-accent/10">
            继续队列
          </button>
        )}
        {failedCount > 0 && queue?.status !== "running" && queue?.status !== "paused" && (
          <button type="button" onClick={retryFailed} disabled={controlBusy} className="rounded-lg border border-studio-danger/40 px-3 py-1.5 text-xs text-studio-danger hover:bg-studio-danger/10">
            重试失败镜头（{failedCount}）
          </button>
        )}
        <span className="ml-auto text-[10px] text-studio-muted">{statusText}</span>
      </div>

      <p className="mt-2 text-[10px] text-studio-muted">{activeResolutionTier === "fast" ? "快速草稿只处理尚无视频 take 的镜头。" : "原生档会处理尚无视频的镜头，以及已在相机 take 卡片中审核通过的快速草稿；按镜头顺序逐个提交，并继续使用分镜图。"}</p>
      <div className="mt-2">
        <ResourceEstimatePanel
          request={selectedDriver ? {
            model_id: selectedDriver.driver_id,
            modality: "video",
            count: Math.max(1, pendingShots.length),
            duration_seconds: durationSeconds,
            resolution_tier: activeResolutionTier,
            reference_count: 1,
          } : null}
          compact
        />
      </div>
      {controlError && <p className="mt-2 text-[10px] text-studio-danger">{controlError}</p>}
      {queue && (
        <div className="mt-2">
          <div className="flex justify-between text-[10px] text-studio-muted">
            <span>{completedCount} 完成 · {failedCount} 失败 · 共 {queue.shotIds.length}</span>
            {queue.activeShotId && <span>当前：{activeShotName}{queue.activeModelId ? ` · ${queue.activeModelId}` : ""}</span>}
          </div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-studio-bg">
            <div className="h-full rounded-full bg-studio-accent transition-all" style={{ width: progress + "%" }} />
          </div>
          {queue.failureSummary && queue.failureSummary.attempts > queue.shotIds.length && (
            <p className="mt-1 text-[10px] text-studio-muted">
              已重试 {queue.failureSummary.retriedShots} 镜 · 备用模型接管 {queue.failureSummary.fallbackShots} 镜
            </p>
          )}
          {failedCount > 0 && (
            <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto text-[10px] text-studio-danger">
              {queue.failedShots.map((item) => (
                <li key={item.shotId} className="flex items-start gap-2">
                  <span className="min-w-0 flex-1 break-words">{item.name}：{item.error}</span>
                  <button
                    type="button"
                    onClick={() => retryFailedShot(item.shotId)}
                    disabled={controlBusy || queue.status === "running" || queue.status === "paused"}
                    aria-label={`只重试 ${item.name}`}
                    className="shrink-0 rounded border border-studio-danger/40 px-2 py-1 text-[10px] text-studio-danger hover:bg-studio-danger/10 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    只重试
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
