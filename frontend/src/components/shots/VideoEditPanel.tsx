"use client";

import { useEffect, useMemo, useState } from "react";
import {
  acceptVideoEditRequest,
  checkShotVideoStatus,
  createVideoEditRequest,
  listVideoEditRequests,
  rejectVideoEditRequest,
  rollbackVideoEditRequest,
  selectVideoTake,
  type ShotResponse,
  type VideoEditRegion,
  type VideoEditRequestRecord,
  type VideoEditScope,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { useGenerationPolling } from "@/lib/useGenerationPolling";
import { Check, ChevronDown, ChevronRight, Film, Loader2, RotateCcw, Sparkles, X } from "lucide-react";

const scopeLabels: Record<VideoEditScope, string> = {
  visual: "画面/动作",
  story: "叙事动作",
  environment: "环境/道具",
  style: "风格/光照",
  region: "局部区域",
};

const statusLabels: Record<string, string> = {
  submitting: "提交中",
  submitted: "等待生成",
  completed: "待审核",
  accepted: "已接受",
  rejected: "已拒绝",
  rolled_back: "已回退",
  failed: "失败",
};

interface Props {
  shot: ShotResponse;
  projectId: string;
  onRefresh: () => Promise<void>;
}

function statusClass(status: string) {
  if (status === "accepted") return "text-studio-success";
  if (status === "failed") return "text-studio-danger";
  if (status === "completed") return "text-studio-accent";
  return "text-studio-muted";
}

export function VideoEditPanel({ shot, projectId, onRefresh }: Props) {
  const { selectedVideoDriver, videoDrivers } = useStudioStore();
  const poll = useGenerationPolling();
  const takes = useMemo(() => shot.video_takes || [], [shot.video_takes]);
  const initialTake = takes.find((take) => take.selected)?.id || takes[0]?.id || "";
  const [show, setShow] = useState(false);
  const [sourceTakeId, setSourceTakeId] = useState(initialTake);
  const [scope, setScope] = useState<VideoEditScope>("visual");
  const [instruction, setInstruction] = useState("");
  const [startSeconds, setStartSeconds] = useState(0);
  const [endSeconds, setEndSeconds] = useState(2);
  const [modelId, setModelId] = useState(selectedVideoDriver);
  const [region, setRegion] = useState<VideoEditRegion>({ x: 0, y: 0, width: 1, height: 1 });
  const [replaceTimeline, setReplaceTimeline] = useState(true);
  const [requests, setRequests] = useState<VideoEditRequestRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSourceTakeId((current) => takes.some((take) => take.id === current) ? current : initialTake);
  }, [shot.id, takes, initialTake]);

  useEffect(() => {
    if (!modelId) setModelId(selectedVideoDriver);
  }, [modelId, selectedVideoDriver]);

  const loadRequests = async () => {
    setLoading(true);
    try {
      const response = await listVideoEditRequests(projectId, shot.id);
      setRequests(response.requests || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载视频编辑请求失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (show) void loadRequests();
    // The panel intentionally reloads when opened or when the shot changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, shot.id]);

  const handleSubmit = async () => {
    if (!sourceTakeId || !instruction.trim()) {
      setError("请选择源 take 并填写修改说明");
      return;
    }
    if (endSeconds <= startSeconds) {
      setError("结束时间必须大于开始时间");
      return;
    }
    if (scope === "region" && (region.x + region.width > 1 || region.y + region.height > 1)) {
      setError("局部区域必须保持在 0～1 的归一化画面范围内");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const activeTake = takes.find((take) => take.selected);
      if (!activeTake || activeTake.id !== sourceTakeId) {
        await selectVideoTake(projectId, shot.id, sourceTakeId);
      }
      const response = await createVideoEditRequest(projectId, shot.id, {
        source_take_id: sourceTakeId,
        scope,
        instruction: instruction.trim(),
        start_seconds: startSeconds,
        end_seconds: endSeconds,
        model_id: modelId,
        region: scope === "region" ? region : undefined,
      });
      const jobId = response.generation?.job_id || response.job_id;
      if (!jobId || !response.replacement_take_id) {
        throw new Error("后端没有返回可追踪的编辑任务");
      }
      setMessage("修改片段已提交，生成完成后会出现在待审核列表");
      await loadRequests();
      poll.startPolling(
        () => checkShotVideoStatus(jobId, modelId),
        async () => {
          await loadRequests();
          await onRefresh();
          setBusy(false);
          setMessage("修改片段已生成，请先比较原 take 和替代 take，再决定接受或回退");
        },
        { intervalMs: 3000, jobId },
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交视频编辑失败");
      setBusy(false);
    }
  };

  const handlePreviewTake = async (takeId: string) => {
    setBusy(true);
    setError(null);
    try {
      await selectVideoTake(projectId, shot.id, takeId);
      await onRefresh();
      setMessage("已切换当前预览 take；这不会自动替换时间线");
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换预览 take 失败");
    } finally {
      setBusy(false);
    }
  };

  const handleDecision = async (item: VideoEditRequestRecord, action: "accept" | "reject" | "rollback") => {
    setBusy(true);
    setError(null);
    try {
      if (action === "accept") await acceptVideoEditRequest(projectId, shot.id, item.id, replaceTimeline);
      if (action === "reject") await rejectVideoEditRequest(projectId, shot.id, item.id);
      if (action === "rollback") await rollbackVideoEditRequest(projectId, shot.id, item.id);
      await loadRequests();
      await onRefresh();
      setMessage(action === "accept" ? "修改已接受并写入时间线" : action === "rollback" ? "修改已回退，原 take 已恢复" : "修改请求已拒绝");
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新视频编辑决定失败");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (poll.error) {
      setError(poll.error);
      setBusy(false);
    }
  }, [poll.error]);

  return (
    <div
      className="rounded-lg border border-studio-border bg-studio-panel p-3 cursor-pointer touch-manipulation lg:cursor-default"
      onClick={(event) => {
        if (show || window.innerWidth >= 1024) return;
        if ((event.target as HTMLElement).closest("button, a, input, textarea, select")) return;
        setShow(true);
      }}
    >
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold">
          <Film className="h-3.5 w-3.5 text-studio-accent" /> Video Rewrite & Local Repair
        </h3>
        <button
          type="button"
          onClick={() => setShow((value) => !value)}
          className="rounded-lg p-1 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-accent"
          aria-label={show ? "Collapse video edit" : "Open video edit"}
        >
          {show ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>
      </div>
      {!show && <p className="mt-1 text-[10px] text-studio-muted">按范围重写动作、环境、风格或局部区域；生成后先比较，再接受或回退。</p>}

      {show && (
        <div className="mt-3 space-y-2">
          {takes.length === 0 ? (
            <p className="rounded-lg border border-dashed border-studio-border p-3 text-center text-[10px] text-studio-muted">当前镜头还没有视频 take。</p>
          ) : (
            <>
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                <label className="text-[9px] text-studio-muted">源 take
                  <select value={sourceTakeId} onChange={(event) => setSourceTakeId(event.target.value)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1.5 text-[10px] text-studio-text">
                    {takes.map((take) => <option key={take.id} value={take.id}>{take.id}{take.selected ? "（当前）" : ""}</option>)}
                  </select>
                </label>
                <label className="text-[9px] text-studio-muted">编辑范围
                  <select value={scope} onChange={(event) => setScope(event.target.value as VideoEditScope)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1.5 text-[10px] text-studio-text">
                    {Object.entries(scopeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
              </div>

              <label className="block text-[9px] text-studio-muted">修改说明
                <textarea value={instruction} onChange={(event) => setInstruction(event.target.value)} rows={2} placeholder="例如：让角色在 2 秒处抬起右手，保持脸部、镜头和背景连续" className="mt-1 w-full resize-none rounded-lg border border-studio-border bg-studio-bg p-1.5 text-[10px] text-studio-text" />
              </label>

              <div className="flex flex-wrap items-center gap-2 text-[10px] text-studio-muted">
                <label>开始 <input type="number" min={0} step={0.1} value={startSeconds} onChange={(event) => setStartSeconds(Math.max(0, Number(event.target.value) || 0))} className="ml-1 w-16 rounded border border-studio-border bg-studio-bg px-1.5 py-1" /></label>
                <label>结束 <input type="number" min={0.1} step={0.1} value={endSeconds} onChange={(event) => setEndSeconds(Math.max(0.1, Number(event.target.value) || 0.1))} className="ml-1 w-16 rounded border border-studio-border bg-studio-bg px-1.5 py-1" /></label>
                <label className="min-w-[145px] flex-1">模型
                  <select value={modelId} onChange={(event) => setModelId(event.target.value)} className="ml-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1">
                    {videoDrivers.length > 0 ? videoDrivers.map((driver) => <option key={driver.driver_id} value={driver.driver_id}>{driver.display_name || driver.driver_id}</option>) : <option value={modelId}>{modelId}</option>}
                  </select>
                </label>
              </div>

              {scope === "region" && (
                <div className="grid grid-cols-4 gap-1.5 rounded-lg border border-studio-border bg-studio-bg/40 p-2 text-[9px] text-studio-muted">
                  {(["x", "y", "width", "height"] as const).map((key) => (
                    <label key={key}>{key}
                      <input type="number" min={0} max={1} step={0.01} value={region[key]} onChange={(event) => setRegion((current) => ({ ...current, [key]: Math.min(1, Math.max(0, Number(event.target.value) || 0)) }))} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1 py-1 text-[10px]" />
                    </label>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-1.5">
                <button type="button" onClick={handleSubmit} disabled={busy || poll.isRunning} className="flex items-center gap-1 rounded-lg bg-studio-accent px-2.5 py-1.5 text-[10px] font-medium text-white hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40">
                  {poll.isRunning ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                  {poll.isRunning ? (poll.status || "生成中") : "提交改写"}
                </button>
                <label className="flex items-center gap-1 text-[10px] text-studio-muted">
                  <input type="checkbox" checked={replaceTimeline} onChange={(event) => setReplaceTimeline(event.target.checked)} /> 接受时替换时间线
                </label>
                {loading && <Loader2 className="h-3 w-3 animate-spin text-studio-muted" />}
              </div>

              <div className="space-y-1.5 border-t border-studio-border pt-2">
                <p className="text-[9px] font-semibold uppercase tracking-wider text-studio-muted">Edit queue / comparison</p>
                {requests.length === 0 && <p className="text-[10px] text-studio-muted">还没有改写请求。</p>}
                {requests.map((item) => {
                  const sourceId = item.source_take?.id || item.source_take_id;
                  const replacementId = item.replacement_take?.id || item.replacement_take_id;
                  const canReview = item.status === "completed" || item.status === "accepted" || item.status === "rolled_back";
                  return (
                    <div key={item.id} className="rounded-lg border border-studio-border bg-studio-bg/40 p-2 text-[10px]">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium text-studio-text">{scopeLabels[item.scope]}</span>
                        <span className={`ml-auto ${statusClass(item.status)}`}>{statusLabels[item.status] || item.status}</span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-studio-muted">{item.instruction}</p>
                      <p className="mt-1 text-[9px] text-studio-muted">{item.start_seconds.toFixed(2)}s–{item.end_seconds.toFixed(2)}s · {item.id}</p>
                      {item.error && <p className="mt-1 text-studio-danger">{item.error}</p>}
                      {canReview && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          <button type="button" onClick={() => void handlePreviewTake(sourceId)} disabled={busy} className="rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-text">原 take</button>
                          {replacementId && <button type="button" onClick={() => void handlePreviewTake(replacementId)} disabled={busy} className="rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-text">替代 take</button>}
                          {item.status === "completed" && <button type="button" onClick={() => void handleDecision(item, "accept")} disabled={busy} className="ml-auto flex items-center gap-1 rounded bg-studio-success/20 px-1.5 py-1 text-[9px] text-studio-success"><Check className="h-3 w-3" /> 接受</button>}
                          {item.status === "completed" && <button type="button" onClick={() => void handleDecision(item, "reject")} disabled={busy} className="flex items-center gap-1 rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-danger"><X className="h-3 w-3" /> 拒绝</button>}
                          {item.status === "accepted" && <button type="button" onClick={() => void handleDecision(item, "rollback")} disabled={busy} className="ml-auto flex items-center gap-1 rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-accent"><RotateCcw className="h-3 w-3" /> 回退</button>}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
              {message && <p className="text-[10px] text-studio-success">{message}</p>}
              {error && <p role="alert" className="text-[10px] text-studio-danger">{error}</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}
