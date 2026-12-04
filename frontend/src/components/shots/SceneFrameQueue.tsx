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

function readQueue(key: string): QueueState | null {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw) as QueueState;
    if (value.version !== 1 || !Array.isArray(value.shotIds) || !Array.isArray(value.completedShotIds) || !Array.isArray(value.failedShots)) return null;
    return value;
  } catch {
    return null;
  }
}

function storeQueueLocally(key: string, state: QueueState): void {
  try { window.localStorage.setItem(key, JSON.stringify(state)); } catch { /* server remains the source of truth */ }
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
  const refreshShots = useCallback(async () => {
    if (!mounted.current) return;
    const fresh = await fetchShots(projectId, sceneId);
    if (mounted.current) useStudioStore.getState().setShots(fresh);
  }, [projectId, sceneId]);

  const [controlBusy, setControlBusy] = useState(false);
  const [controlError, setControlError] = useState("");
  const controlRequestRef = useRef(false);
  const completedSignatureRef = useRef<string | null>(null);

  useEffect(() => {
    mounted.current = true;
    let cancelled = false;
    let migrationAttempted = false;
    const refresh = async () => {
      let serverState: QueueState | null = null;
      try {
        const value = await fetchSceneQueue(projectId, sceneId, "frame");
        serverState = value as QueueState | null;
      } catch (error) {
        if (!cancelled) console.warn("Could not load the server storyboard queue:", error);
      }
      if (cancelled || !mounted.current || controlRequestRef.current) return;

      if (!serverState && !migrationAttempted) {
        migrationAttempted = true;
        const legacy = readQueue(key);
        if (legacy) {
          try {
            serverState = legacy.status === "running"
              ? await startSceneQueue(projectId, sceneId, "frame", legacy) as QueueState
              : await saveSceneQueue(projectId, sceneId, "frame", legacy) as QueueState;
          } catch (error) {
            console.warn("Could not migrate the local storyboard queue:", error);
            serverState = legacy;
          }
        }
      }
      if (cancelled || !mounted.current || controlRequestRef.current) return;
      if (serverState) {
        storeQueueLocally(key, serverState);
        setQueue((current) => current?.updatedAt === serverState!.updatedAt ? current : serverState);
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
  }, [key, projectId, sceneId, refreshShots]);

  const applyServerState = (value: Record<string, any>) => {
    const next = value as QueueState;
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

  const missingShots = shots.filter((shot) => !shot.frame_image_path);
  const completedCount = queue?.completedShotIds.length || 0;
  const failedCount = queue?.failedShots.length || 0;
  const progress = queue?.shotIds.length
    ? Math.min(100, Math.round(((completedCount + failedCount) / queue.shotIds.length) * 100))
    : 0;
  const activeShotName = shots.find((shot) => shot.id === queue?.activeShotId)?.name || queue?.activeShotId;

  const startMissing = () => {
    if (missingShots.length === 0 || controlBusy) return;
    const next: QueueState = {
      version: 1,
      projectId,
      sceneId,
      modelId,
      shotIds: missingShots.slice().sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0)).map((shot) => shot.id),
      completedShotIds: [],
      failedShots: [],
      status: "running",
      updatedAt: new Date().toISOString(),
    };
    withControl(() => startSceneQueue(projectId, sceneId, "frame", next));
  };
  const pause = () => withControl(() => pauseSceneQueue(projectId, sceneId, "frame"));
  const resume = () => withControl(() => resumeSceneQueue(projectId, sceneId, "frame"));
  const retryFailed = () => withControl(() => retrySceneQueue(projectId, sceneId, "frame", { modelId }));
  const retryFailedShot = (shotId: string) => {
    if (
      !queue
      || queue.status === "running"
      || queue.status === "paused"
      || controlBusy
      || !queue.failedShots.some((item) => item.shotId === shotId)
    ) return;
    withControl(() => retrySceneQueue(projectId, sceneId, "frame", { modelId, shotIds: [shotId] }));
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
          disabled={missingShots.length === 0 || queue?.status === "running" || queue?.status === "paused" || !!queue?.activeShotId || controlBusy}
          className="rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
        >
          批量生成缺失分镜（{missingShots.length}）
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

      {controlError && <p className="mt-2 text-[10px] text-studio-danger">{controlError}</p>}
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
