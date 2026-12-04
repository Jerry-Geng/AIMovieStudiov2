"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  checkShotFrameStatus,
  fetchSceneQueue,
  fetchShots,
  generateShotFrame,
  saveSceneQueue,
  updateShot,
  type GenerationResponse,
  type ShotResponse,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { claimSceneQueue } from "./SceneQueueCoordinator";

type FailedShot = { shotId: string; name: string; error: string };
type QueueState = {
  version: 1;
  projectId: string;
  sceneId: string;
  modelId: string;
  shotIds: string[];
  completedShotIds: string[];
  failedShots: FailedShot[];
  activeShotId?: string;
  activeJobId?: string;
  status: "running" | "paused" | "completed" | "failed";
  updatedAt: string;
};

const activeRuns = new Set<string>();
const serverQueueWrites = new Map<string, Promise<unknown>>();

function enqueueServerSave(key: string, state: QueueState): void {
  const kind = key.startsWith("ai-movie-studio:frame-queue:") ? "frame" : "video";
  const previous = serverQueueWrites.get(key) || Promise.resolve();
  const pending = previous
    .catch(() => undefined)
    .then(() => saveSceneQueue(state.projectId, state.sceneId, kind, state));
  serverQueueWrites.set(key, pending);
  void pending.then(
    () => { if (serverQueueWrites.get(key) === pending) serverQueueWrites.delete(key); },
    (error) => {
      console.warn("Could not persist the scene queue on the server:", error);
      if (serverQueueWrites.get(key) === pending) serverQueueWrites.delete(key);
    },
  );
}

export function findRecoverableSceneQueue(projectId: string): { sceneId: string; updatedAt: string } | null {
  const prefixes = [
    "ai-movie-studio:frame-queue:v1:" + projectId + ":",
    "ai-movie-studio:video-queue:v1:" + projectId + ":",
  ];
  let candidate: QueueState | null = null;
  try {
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index);
      if (!key || !prefixes.some((prefix) => key.startsWith(prefix))) continue;
      const state = readQueue(key);
      if (!state || !["running", "paused", "failed"].includes(state.status)) continue;
      if (!candidate || state.updatedAt > candidate.updatedAt) candidate = state;
    }
  } catch {
    return null;
  }
  return candidate ? { sceneId: candidate.sceneId, updatedAt: candidate.updatedAt } : null;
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
    console.warn("Could not persist the storyboard queue in this browser:", error);
  }
  publish(next);
  enqueueServerSave(key, next);
  return next;
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForFrame(jobId: string, modelId: string): Promise<GenerationResponse> {
  let consecutiveErrors = 0;
  while (true) {
    let result: GenerationResponse;
    try {
      result = await checkShotFrameStatus(jobId, modelId);
      consecutiveErrors = 0;
    } catch (error) {
      consecutiveErrors += 1;
      if (consecutiveErrors >= 5) {
        throw new Error(error instanceof Error ? error.message : "无法查询生成状态");
      }
      await delay(3000);
      continue;
    }
    if (result.status === "completed") return result;
    if (result.status === "failed") throw new Error(result.error_message || "分镜帧生成失败");
    await delay(3000);
  }
}

async function requestFrame(shot: ShotResponse, modelId: string): Promise<GenerationResponse> {
  const recipe = shot.generation_recipe || {};
  const params = recipe.params || {};
  const prompt = params.user_prompt || shot.description || shot.name;
  const refs = params.linked_reference_paths ?? recipe.reference_paths;
  const extra: Record<string, any> = {};
  if (params.loras?.length) extra.loras = params.loras;
  if (params.checkpoint_override) extra.checkpoint_override = params.checkpoint_override;
  if (params.megapixels != null) extra.megapixels = params.megapixels;

  return generateShotFrame(
    shot.id,
    prompt,
    modelId,
    recipe.resolved_negative_prompt || undefined,
    params.width || 1344,
    params.height || 768,
    recipe.seed ?? undefined,
    refs?.length ? refs : undefined,
    recipe.denoise,
    params.cfg,
    params.steps,
    params.horizontal_angle,
    params.vertical_angle,
    params.zoom,
    params.composition_preset,
    Object.keys(extra).length ? extra : undefined,
    params.prompt_override || undefined,
  );
}

async function runQueue(
  key: string,
  initial: QueueState,
  publish: (state: QueueState) => void,
  refreshShots: () => Promise<void>,
): Promise<void> {
  if (activeRuns.has(key)) return;
  const releaseQueue = await claimSceneQueue(key);
  if (!releaseQueue || activeRuns.has(key)) {
    releaseQueue?.();
    return;
  }
  activeRuns.add(key);

  const save = (state: QueueState) => writeQueue(key, state, publish);
  const failShot = (state: QueueState, shotId: string, name: string, error: string) => {
    const latest = readQueue(key) || state;
    const failedShots = latest.failedShots.filter((item) => item.shotId !== shotId);
    failedShots.push({ shotId, name, error });
    return save({ ...latest, failedShots, activeShotId: undefined, activeJobId: undefined });
  };

  try {
    let state = readQueue(key) || initial;
    while (state.status === "running" || (state.status === "paused" && !!state.activeShotId && !!state.activeJobId)) {
      if (state.activeShotId && state.activeJobId) {
        const shotId = state.activeShotId;
        const shotName = shotId;
        try {
          const result = await waitForFrame(state.activeJobId, state.modelId);
          const framePath = result.image_urls?.[0] || result.image_paths?.[0];
          if (!framePath) throw new Error("生成任务已完成，但没有返回分镜帧路径");
          const updatedShot = await updateShot(state.projectId, shotId, { frame_image_path: framePath, status: "frame_generated" });
          if (updatedShot.id !== shotId || updatedShot.frame_image_path !== framePath) {
            throw new Error("分镜帧已生成，但镜头记录没有保存成功");
          }
          const latest = readQueue(key) || state;
          state = save({
            ...latest,
            completedShotIds: [...new Set([...latest.completedShotIds, shotId])],
            failedShots: latest.failedShots.filter((item) => item.shotId !== shotId),
            activeShotId: undefined,
            activeJobId: undefined,
          });
          try {
            await refreshShots();
          } catch (error) {
            console.warn("Could not refresh storyboard after frame generation:", error);
          }
        } catch (error) {
          state = failShot(
            state,
            shotId,
            shotName,
            error instanceof Error ? error.message : "分镜帧生成失败",
          );
        }
        continue;
      }

      const failedIds = new Set(state.failedShots.map((item) => item.shotId));
      const nextShotId = state.shotIds.find(
        (id) => !state.completedShotIds.includes(id) && !failedIds.has(id)
      );
      if (!nextShotId) {
        const latest = readQueue(key) || state;
        state = save({
          ...latest,
          status: latest.failedShots.length ? "failed" : "completed",
          activeShotId: undefined,
          activeJobId: undefined,
        });
        break;
      }

      state = save({ ...state, activeShotId: nextShotId, activeJobId: undefined });
      let shotName = nextShotId;
      try {
        const shot = (await fetchShots(state.projectId, state.sceneId)).find((item) => item.id === nextShotId);
        shotName = shot?.name || nextShotId;
        if (!shot) throw new Error("场景中已找不到这个镜头");
        const response = await requestFrame(shot, state.modelId);
        if (response.status === "failed") throw new Error(response.error_message || "提交生成任务失败");

        if (response.status === "completed") {
          const framePath = response.image_urls?.[0] || response.image_paths?.[0];
          if (!framePath) throw new Error("生成完成，但没有返回分镜帧路径");
          const updatedShot = await updateShot(state.projectId, nextShotId, { frame_image_path: framePath, status: "frame_generated" });
          if (updatedShot.id !== nextShotId || updatedShot.frame_image_path !== framePath) {
            throw new Error("分镜帧已生成，但镜头记录没有保存成功");
          }
          const latest = readQueue(key) || state;
          state = save({
            ...latest,
            completedShotIds: [...new Set([...latest.completedShotIds, nextShotId])],
            activeShotId: undefined,
          });
          try {
            await refreshShots();
          } catch (error) {
            console.warn("Could not refresh storyboard after frame generation:", error);
          }
          continue;
        }

        if (!response.job_id) throw new Error("生成服务没有返回任务编号");
        const latest = readQueue(key) || state;
        state = save({ ...latest, activeShotId: nextShotId, activeJobId: response.job_id });
      } catch (error) {
        state = failShot(
          state,
          nextShotId,
          shotName,
          error instanceof Error ? error.message : "无法提交生成任务",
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
          .map((id) => ({ shotId: id, name: id, error: message }))
      );
      save({ ...latest, failedShots, status: "failed", activeShotId: undefined, activeJobId: undefined });
    }
  } finally {
    activeRuns.delete(key);
    releaseQueue();
  }
}

export function SceneFrameQueue({
  projectId,
  sceneId,
  shots,
  modelId,
}: {
  projectId: string;
  sceneId: string;
  shots: ShotResponse[];
  modelId: string;
}) {
  const key = useMemo(
    () => "ai-movie-studio:frame-queue:v1:" + projectId + ":" + sceneId,
    [projectId, sceneId],
  );
  const [queue, setQueue] = useState<QueueState | null>(null);
  const mounted = useRef(false);
  const publish = useCallback((next: QueueState) => {
    if (mounted.current) {
      setQueue((current) => current?.updatedAt === next.updatedAt ? current : next);
    }
  }, []);
  const refreshShots = useCallback(async () => {
    if (!mounted.current) return;
    const fresh = await fetchShots(projectId, sceneId);
    if (mounted.current) useStudioStore.getState().setShots(fresh);
  }, [projectId, sceneId]);

  useEffect(() => {
    mounted.current = true;
    let cancelled = false;
    const refresh = async () => {
      let serverState: Record<string, any> | null = null;
      let serverReadSucceeded = false;
      try {
        serverState = await fetchSceneQueue(projectId, sceneId, "frame");
        serverReadSucceeded = true;
      } catch (error) {
        console.warn("Could not load the server storyboard queue:", error);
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
  const missingShots = shots.filter((shot) => !shot.frame_image_path);
  const completedCount = queue?.completedShotIds.length || 0;
  const failedCount = queue?.failedShots.length || 0;
  const progress = queue?.shotIds.length
    ? Math.min(100, Math.round(((completedCount + failedCount) / queue.shotIds.length) * 100))
    : 0;
  const activeShotName = shots.find((shot) => shot.id === queue?.activeShotId)?.name || queue?.activeShotId;

  const startMissing = () => {
    if (missingShots.length === 0 || activeRuns.has(key)) return;
    const next: QueueState = {
      version: 1,
      projectId,
      sceneId,
      modelId,
      shotIds: missingShots
        .slice()
        .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0))
        .map((shot) => shot.id),
      completedShotIds: [],
      failedShots: [],
      status: "running",
      updatedAt: new Date().toISOString(),
    };
    persist(next);
    void runQueue(key, next, publish, refreshShots);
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
    const next: QueueState = {
      ...queue,
      shotIds: queue.failedShots.map((item) => item.shotId),
      completedShotIds: [],
      failedShots: [],
      activeShotId: undefined,
      activeJobId: undefined,
      status: "running",
      updatedAt: new Date().toISOString(),
    };
    persist(next);
    void runQueue(key, next, publish, refreshShots);
  };

  const statusText = queue?.status === "running"
    ? "生成中"
    : queue?.status === "paused"
      ? "已暂停"
      : queue?.status === "failed"
        ? "已结束，存在失败镜头"
        : queue?.status === "completed"
          ? "队列完成"
          : "仅生成当前场景中尚无画面的镜头";

  return (
    <section className="mb-4 rounded-xl border border-studio-border bg-studio-panel/50 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={startMissing}
          disabled={missingShots.length === 0 || queue?.status === "running" || !!queue?.activeShotId}
          className="rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
        >
          批量生成缺失分镜（{missingShots.length}）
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
