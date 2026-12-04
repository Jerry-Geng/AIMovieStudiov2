"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  checkShotVideoStatus,
  fetchSceneQueue,
  fetchShots,
  generateShotVideo,
  saveSceneQueue,
  type ShotResponse,
  type ShotVideoResponse,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { claimSceneQueue } from "./SceneQueueCoordinator";

type FailedShot = { shotId: string; name: string; error: string };
type QueueState = {
  version: 1;
  projectId: string;
  sceneId: string;
  modelId: string;
  durationSeconds: number;
  shotIds: string[];
  completedShotIds: string[];
  failedShots: FailedShot[];
  activeShotId?: string;
  activeJobId?: string;
  activeTakeId?: string;
  status: "running" | "paused" | "completed" | "failed";
  updatedAt: string;
};

const activeRuns = new Set<string>();
const serverQueueWrites = new Map<string, Promise<unknown>>();

function enqueueServerSave(key: string, state: QueueState): void {
  const previous = serverQueueWrites.get(key) || Promise.resolve();
  const pending = previous
    .catch(() => undefined)
    .then(() => saveSceneQueue(state.projectId, state.sceneId, "video", state));
  serverQueueWrites.set(key, pending);
  void pending.then(
    () => { if (serverQueueWrites.get(key) === pending) serverQueueWrites.delete(key); },
    (error) => {
      console.warn("Could not persist the scene video queue on the server:", error);
      if (serverQueueWrites.get(key) === pending) serverQueueWrites.delete(key);
    },
  );
}

function readQueue(key: string): QueueState | null {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw) as QueueState;
    if (
      value.version !== 1 ||
      !Array.isArray(value.shotIds) ||
      !Array.isArray(value.completedShotIds) ||
      !Array.isArray(value.failedShots)
    ) return null;
    return value;
  } catch {
    return null;
  }
}

function writeQueue(key: string, state: QueueState, publish: (state: QueueState) => void): QueueState {
  const next = { ...state, updatedAt: new Date().toISOString() };
  try {
    window.localStorage.setItem(key, JSON.stringify(next));
  } catch (error) {
    console.warn("Could not persist the video queue in this browser:", error);
  }
  publish(next);
  enqueueServerSave(key, next);
  return next;
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForVideo(jobId: string, modelId: string): Promise<ShotVideoResponse> {
  let consecutiveErrors = 0;
  while (true) {
    let result: ShotVideoResponse;
    try {
      result = await checkShotVideoStatus(jobId, modelId);
      consecutiveErrors = 0;
    } catch (error) {
      consecutiveErrors += 1;
      if (consecutiveErrors >= 5) {
        throw new Error(error instanceof Error ? error.message : "无法查询视频生成状态");
      }
      await delay(3000);
      continue;
    }
    if (result.status === "completed") return result;
    if (result.status === "failed") throw new Error(result.error_message || "镜头视频生成失败");
    await delay(3000);
  }
}

async function runQueue(
  key: string,
  initial: QueueState,
  publish: (state: QueueState) => void,
  refreshShots: () => Promise<ShotResponse[]>,
): Promise<void> {
  if (activeRuns.has(key)) return;
  const releaseQueue = await claimSceneQueue(key);
  if (!releaseQueue || activeRuns.has(key)) {
    releaseQueue?.();
    return;
  }
  activeRuns.add(key);

  const save = (state: QueueState) => writeQueue(key, state, publish);
  const markCompleted = (state: QueueState, shotId: string) => {
    const latest = readQueue(key) || state;
    return save({
      ...latest,
      completedShotIds: [...new Set([...latest.completedShotIds, shotId])],
      failedShots: latest.failedShots.filter((item) => item.shotId !== shotId),
      activeShotId: undefined,
      activeJobId: undefined,
      activeTakeId: undefined,
    });
  };
  const failShot = (state: QueueState, shotId: string, name: string, error: string) => {
    const latest = readQueue(key) || state;
    const failedShots = latest.failedShots.filter((item) => item.shotId !== shotId);
    failedShots.push({ shotId, name, error });
    return save({ ...latest, failedShots, activeShotId: undefined, activeJobId: undefined, activeTakeId: undefined });
  };

  try {
    let state = readQueue(key) || initial;
    while (state.status === "running" || (state.status === "paused" && !!state.activeShotId && !!state.activeJobId)) {
      if (state.activeShotId && state.activeJobId) {
        const shotId = state.activeShotId;
        let shotName = shotId;
        try {
          const result = await waitForVideo(state.activeJobId, state.modelId);
          if (!result.video_url && !result.video_path) {
            throw new Error("视频任务已完成，但没有返回视频路径");
          }
          const freshShots = await refreshShots();
          const persistedShot = freshShots.find((shot) => shot.id === shotId);
          shotName = persistedShot?.name || shotId;
          const persistedTake = persistedShot?.video_takes?.find((take) => take.id === state.activeTakeId);
          if (!persistedTake) {
            throw new Error("视频已生成，但对应 take 尚未保存到镜头记录");
          }
          state = markCompleted(state, shotId);
        } catch (error) {
          state = failShot(
            state,
            shotId,
            shotName,
            error instanceof Error ? error.message : "镜头视频生成失败",
          );
        }
        continue;
      }

      const failedIds = new Set(state.failedShots.map((item) => item.shotId));
      const nextShotId = state.shotIds.find(
        (id) => !state.completedShotIds.includes(id) && !failedIds.has(id),
      );
      if (!nextShotId) {
        const latest = readQueue(key) || state;
        state = save({
          ...latest,
          status: latest.failedShots.length ? "failed" : "completed",
          activeShotId: undefined,
          activeJobId: undefined,
          activeTakeId: undefined,
        });
        break;
      }

      state = save({ ...state, activeShotId: nextShotId, activeJobId: undefined, activeTakeId: undefined });
      let shotName = nextShotId;
      try {
        const shot = (await refreshShots()).find((item) => item.id === nextShotId);
        shotName = shot?.name || nextShotId;
        if (!shot) throw new Error("场景中已找不到这个镜头");
        if (!shot.frame_image_path) throw new Error("该镜头没有分镜帧，请先生成分镜图");
        if (shot.video_clip_path || shot.video_takes?.length) {
          state = markCompleted(state, nextShotId);
          continue;
        }

        const response = await generateShotVideo({
          project_id: state.projectId,
          shot_id: shot.id,
          prompt: shot.description || shot.name,
          model_id: state.modelId,
          mode: "i2v",
          duration_seconds: state.durationSeconds,
          first_frame_path: shot.frame_image_path,
          aspect_ratio: "16:9",
          skip_continuity: false,
        });
        if (response.status === "failed") throw new Error(response.error_message || "提交视频生成任务失败");
        if (!response.job_id) throw new Error("视频生成服务没有返回任务编号");
        if (!response.take_id) throw new Error("视频生成服务没有返回 take 编号，无法安全恢复该任务");

        const latest = readQueue(key) || state;
        state = save({
          ...latest,
          activeShotId: nextShotId,
          activeJobId: response.job_id,
          activeTakeId: response.take_id,
        });
      } catch (error) {
        state = failShot(
          state,
          nextShotId,
          shotName,
          error instanceof Error ? error.message : "无法提交视频生成任务",
        );
      }
    }
  } catch (error) {
    const latest = readQueue(key) || initial;
    if (latest.activeShotId) {
      failShot(
        latest,
        latest.activeShotId,
        latest.activeShotId,
        error instanceof Error ? error.message : "队列处理失败",
      );
    } else {
      const message = error instanceof Error ? error.message : "队列处理失败";
      const completed = new Set(latest.completedShotIds);
      const alreadyFailed = new Set(latest.failedShots.map((item) => item.shotId));
      const failedShots = latest.failedShots.concat(
        latest.shotIds
          .filter((id) => !completed.has(id) && !alreadyFailed.has(id))
          .map((id) => ({ shotId: id, name: id, error: message })),
      );
      save({ ...latest, failedShots, status: "failed", activeShotId: undefined, activeJobId: undefined, activeTakeId: undefined });
    }
  } finally {
    activeRuns.delete(key);
    releaseQueue();
  }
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
  const availableDrivers = videoDrivers.filter((driver) => driver.supported_features?.includes("image_to_video"));
  const selectedDriver = availableDrivers.find((driver) => driver.driver_id === selectedVideoDriver) || availableDrivers[0];
  const [durationSeconds, setDurationSeconds] = useState(5);
  const [queue, setQueue] = useState<QueueState | null>(null);
  const mounted = useRef(false);
  const publish = useCallback((next: QueueState) => {
    if (mounted.current) setQueue((current) => current?.updatedAt === next.updatedAt ? current : next);
  }, []);
  const refreshShots = useCallback(async () => {
    const fresh = await fetchShots(projectId, sceneId);
    if (mounted.current) useStudioStore.getState().setShots(fresh);
    return fresh;
  }, [projectId, sceneId]);

  useEffect(() => {
    mounted.current = true;
    let cancelled = false;
    const refresh = async () => {
      let serverState: Record<string, any> | null = null;
      let serverReadSucceeded = false;
      try {
        serverState = await fetchSceneQueue(projectId, sceneId, "video");
        serverReadSucceeded = true;
      } catch (error) {
        console.warn("Could not load the server scene video queue:", error);
      }
      if (cancelled || !mounted.current) return;

      let existing = readQueue(key);
      if (serverState && (!existing || serverState.updatedAt > existing.updatedAt)) {
        existing = serverState as QueueState;
        try { window.localStorage.setItem(key, JSON.stringify(existing)); } catch { /* server copy remains available */ }
      } else if (existing && serverReadSucceeded && (!serverState || existing.updatedAt > serverState.updatedAt)) {
        enqueueServerSave(key, existing);
      }

      if (existing) {
        setQueue((current) => current?.updatedAt === existing!.updatedAt ? current : existing);
        if (existing.status === "running" && !activeRuns.has(key)) {
          void runQueue(key, existing, publish, refreshShots);
        }
      } else {
        setQueue(null);
      }
    };
    void refresh();
    const timer = setInterval(() => { void refresh(); }, 5000);
    return () => {
      cancelled = true;
      mounted.current = false;
      clearInterval(timer);
    };
  }, [key, projectId, sceneId, publish, refreshShots]);

  const persist = useCallback((state: QueueState) => writeQueue(key, state, publish), [key, publish]);
  const pendingShots = shots.filter((shot) =>
    !shot.hidden && !!shot.frame_image_path && !shot.video_clip_path && !(shot.video_takes?.length),
  );
  const completedCount = queue?.completedShotIds.length || 0;
  const failedCount = queue?.failedShots.length || 0;
  const progress = queue?.shotIds.length
    ? Math.min(100, Math.round(((completedCount + failedCount) / queue.shotIds.length) * 100))
    : 0;
  const activeShotName = shots.find((shot) => shot.id === queue?.activeShotId)?.name || queue?.activeShotId;
  const queueBusy = queue?.status === "running" || (!!queue?.activeShotId && !!queue.activeJobId);
  const maxDuration = selectedDriver?.max_duration_seconds || 15;

  const startQueue = (shotIds: string[]) => {
    if (!shotIds.length || !selectedDriver || activeRuns.has(key)) return;
    const next: QueueState = {
      version: 1,
      projectId,
      sceneId,
      modelId: selectedDriver.driver_id,
      durationSeconds: Math.min(durationSeconds, selectedDriver.max_duration_seconds || durationSeconds),
      shotIds,
      completedShotIds: [],
      failedShots: [],
      status: "running",
      updatedAt: new Date().toISOString(),
    };
    persist(next);
    void runQueue(key, next, publish, refreshShots);
  };

  const startMissing = () => {
    const shotIds = pendingShots
      .slice()
      .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0))
      .map((shot) => shot.id);
    startQueue(shotIds);
  };
  const pause = () => {
    if (!queue || queue.status !== "running") return;
    persist({ ...queue, status: "paused" });
  };
  const resume = () => {
    if (!queue) return;
    const next = { ...queue, status: "running" as const };
    persist(next);
    void runQueue(key, next, publish, refreshShots);
  };
  const retryFailed = () => {
    if (!queue || failedCount === 0 || activeRuns.has(key)) return;
    const next = {
      ...queue,
      modelId: selectedDriver?.driver_id || queue.modelId,
      durationSeconds,
      shotIds: queue.failedShots.map((item) => item.shotId),
      completedShotIds: [],
      failedShots: [],
      activeShotId: undefined,
      activeJobId: undefined,
      activeTakeId: undefined,
      status: "running" as const,
    };
    persist(next);
    void runQueue(key, next, publish, refreshShots);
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
          <select
            value={selectedDriver?.driver_id || ""}
            onChange={(event) => setSelectedVideoDriver(event.target.value)}
            disabled={queueBusy || availableDrivers.length === 0}
            className="max-w-44 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
          >
            {availableDrivers.map((driver) => (
              <option key={driver.driver_id} value={driver.driver_id}>{driver.display_name}</option>
            ))}
          </select>
        </label>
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
            disabled={queueBusy}
            className="w-16 rounded border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
          />
          秒
        </label>
        <button
          type="button"
          onClick={startMissing}
          disabled={pendingShots.length === 0 || queueBusy || !selectedDriver}
          className="rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
        >
          批量生成缺失视频（{pendingShots.length}）
        </button>
        {queue?.status === "running" && (
          <button type="button" onClick={pause} className="rounded-lg border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:text-studio-text">
            当前镜头完成后暂停
          </button>
        )}
        {queue?.status === "paused" && (
          <button type="button" onClick={resume} className="rounded-lg border border-studio-accent/50 px-3 py-1.5 text-xs text-studio-accent hover:bg-studio-accent/10">
            继续队列
          </button>
        )}
        {failedCount > 0 && queue?.status !== "running" && (
          <button type="button" onClick={retryFailed} className="rounded-lg border border-studio-danger/40 px-3 py-1.5 text-xs text-studio-danger hover:bg-studio-danger/10">
            重试失败镜头（{failedCount}）
          </button>
        )}
        <span className="ml-auto text-[10px] text-studio-muted">{statusText}</span>
      </div>

      <p className="mt-2 text-[10px] text-studio-muted">只处理已有分镜图且没有视频 take 的镜头；按镜头顺序逐个提交，画面使用各自的分镜图。</p>
      {queue && (
        <div className="mt-2">
          <div className="flex justify-between text-[10px] text-studio-muted">
            <span>{completedCount} 完成 · {failedCount} 失败 · 共 {queue.shotIds.length}</span>
            {queue.activeShotId && <span>当前：{activeShotName}</span>}
          </div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-studio-bg">
            <div className="h-full rounded-full bg-studio-accent transition-all" style={{ width: progress + "%" }} />
          </div>
          {failedCount > 0 && (
            <ul className="mt-2 space-y-1 text-[10px] text-studio-danger">
              {queue.failedShots.slice(0, 3).map((item) => (
                <li key={item.shotId}>{item.name}：{item.error}</li>
              ))}
              {failedCount > 3 && <li>另有 {failedCount - 3} 个失败镜头</li>}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
