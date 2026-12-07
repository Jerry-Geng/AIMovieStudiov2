"use client";

import { useEffect, useMemo, useState } from "react";
import {
  acceptFrameCleanupRequest,
  createFrameCleanupRequest,
  listFrameCleanupRequests,
  pollFrameCleanupRequest,
  registerFrameCleanupPreview,
  rejectFrameCleanupRequest,
  rollbackFrameCleanupRequest,
  saveImageFromUrl,
  type FrameCleanupKind,
  type FrameCleanupRecord,
  type FrameCleanupRegion,
  type ShotResponse,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { useGenerationPolling } from "@/lib/useGenerationPolling";
import { Check, ChevronDown, ChevronRight, Eraser, Loader2, RefreshCw, RotateCcw, Sparkles, X } from "lucide-react";

const kindLabels: Record<FrameCleanupKind, string> = {
  subtitle: "去字幕/烧录文字",
  watermark: "去水印/Logo",
  object: "移除物体",
  blemish: "画面瑕疵",
  custom: "自定义清理",
};

const statusLabels: Record<string, string> = {
  submitting: "提交中",
  submitted: "等待生成",
  completed: "待预览",
  preview_ready: "待审核",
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
  if (status === "preview_ready") return "text-studio-accent";
  return "text-studio-muted";
}

export function FrameCleanupPanel({ shot, projectId, onRefresh }: Props) {
  const { imageDrivers, selectedStoryboardDriver } = useStudioStore();
  const poll = useGenerationPolling();
  const [show, setShow] = useState(false);
  const [kind, setKind] = useState<FrameCleanupKind>("subtitle");
  const [instruction, setInstruction] = useState("");
  const [autoDetect, setAutoDetect] = useState(true);
  const [useRegion, setUseRegion] = useState(false);
  const [region, setRegion] = useState<FrameCleanupRegion>({ x: 0.25, y: 0.25, width: 0.5, height: 0.5 });
  const [modelId, setModelId] = useState(selectedStoryboardDriver || "qwen_image_edit");
  const [replaceTimeline, setReplaceTimeline] = useState(true);
  const [requests, setRequests] = useState<FrameCleanupRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cleanupDrivers = useMemo(() => imageDrivers.filter((driver) => driver.driver_id === "qwen_image_edit" || driver.supported_features.includes("image_to_image")), [imageDrivers]);

  useEffect(() => {
    if (!modelId || (cleanupDrivers.length > 0 && !cleanupDrivers.some((driver) => driver.driver_id === modelId))) {
      setModelId(cleanupDrivers[0]?.driver_id || "qwen_image_edit");
    }
  }, [cleanupDrivers, modelId]);

  const loadRequests = async () => {
    setLoading(true);
    try {
      const response = await listFrameCleanupRequests(projectId, shot.id);
      setRequests(response.requests || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载画面清理请求失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (show) void loadRequests();
    // Reload when opened or when the shot frame changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, shot.id, shot.frame_image_path, shot.generation_recipe?.params?.frame_revision]);

  const handleSubmit = async () => {
    if (!shot.frame_image_path) return;
    if (kind === "custom" && !instruction.trim()) {
      setError("自定义清理需要填写说明");
      return;
    }
    if (useRegion && (region.x + region.width > 1 || region.y + region.height > 1)) {
      setError("清理区域必须保持在 0～1 的归一化画面范围内");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const response = await createFrameCleanupRequest(projectId, shot.id, {
        kind,
        instruction: instruction.trim(),
        auto_detect: autoDetect,
        region: useRegion ? region : undefined,
        model_id: modelId,
        source_frame_path: shot.frame_image_path,
        source_frame_version: Number(shot.generation_recipe?.params?.frame_revision || 1),
      });
      const jobId = response.generation?.job_id || response.request.job_id;
      if (!jobId) throw new Error("后端没有返回可追踪的清理任务");
      useStudioStore.getState().addActiveFrameJob({ job_id: jobId, model_id: modelId, shot_id: shot.id, on_complete: "update_shot" });
      setMessage("清理预览已提交，生成完成后会自动保存预览版本");
      await loadRequests();
      poll.startPolling(
        async () => {
          const status = await pollFrameCleanupRequest(projectId, shot.id, response.request.id);
          if (status.request.status === "failed") return { status: "failed", error_message: status.request.error || "Frame cleanup failed" };
          if (status.request.status === "completed" && !status.request.preview_path) {
            const remotePath = status.request.output_paths?.[0];
            if (!remotePath) return { status: "failed", error_message: "清理完成但没有返回预览图片" };
            const saved = await saveImageFromUrl(projectId, remotePath);
            const registered = await registerFrameCleanupPreview(projectId, shot.id, response.request.id, saved.image_url);
            status.request = registered;
          }
          return { status: status.request.preview_path ? "completed" : status.request.status };
        },
        async () => {
          await loadRequests();
          setBusy(false);
          setMessage("清理预览已保存，请比较结果后再接受或回退");
        },
        { intervalMs: 3000, jobId },
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交画面清理失败");
      setBusy(false);
    }
  };

  const handleDecision = async (item: FrameCleanupRecord, action: "accept" | "reject" | "rollback") => {
    setBusy(true);
    setError(null);
    try {
      if (action === "accept") await acceptFrameCleanupRequest(projectId, shot.id, item.id, replaceTimeline);
      if (action === "reject") await rejectFrameCleanupRequest(projectId, shot.id, item.id);
      if (action === "rollback") await rollbackFrameCleanupRequest(projectId, shot.id, item.id);
      await loadRequests();
      await onRefresh();
      setMessage(action === "accept" ? "清理结果已接受并写入分镜帧版本" : action === "rollback" ? "清理结果已回退，原分镜帧已恢复" : "清理预览已拒绝");
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新清理决定失败");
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
        <h3 className="flex items-center gap-1.5 text-xs font-semibold"><Eraser className="h-3.5 w-3.5 text-studio-accent" /> Frame Cleanup / Remove Text</h3>
        <div className="flex items-center gap-1">
          {show && <button type="button" onClick={() => void loadRequests()} disabled={loading} className="rounded p-1 text-studio-muted hover:text-studio-text" title="刷新清理请求"><RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /></button>}
          <button type="button" onClick={() => setShow((value) => !value)} className="rounded-lg p-1 text-studio-muted hover:bg-studio-panelHover hover:text-studio-accent" aria-label={show ? "Collapse frame cleanup" : "Open frame cleanup"}>{show ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</button>
        </div>
      </div>
      {!show && <p className="mt-1 text-[10px] text-studio-muted">自动检测或限定区域移除字幕、水印、物体和画面瑕疵；结果先预览，接受后才成为新帧版本。</p>}

      {show && <div className="mt-3 space-y-2">
        {!shot.frame_image_path ? <p className="rounded-lg border border-dashed border-studio-border p-3 text-center text-[10px] text-studio-muted">当前镜头还没有分镜帧。</p> : <>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            <label className="text-[9px] text-studio-muted">清理类型<select value={kind} onChange={(event) => setKind(event.target.value as FrameCleanupKind)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1.5 text-[10px] text-studio-text">{Object.entries(kindLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
            <label className="text-[9px] text-studio-muted">图像模型<select value={modelId} onChange={(event) => setModelId(event.target.value)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1.5 text-[10px] text-studio-text">{cleanupDrivers.length > 0 ? cleanupDrivers.map((driver) => <option key={driver.driver_id} value={driver.driver_id}>{driver.display_name}</option>) : <option value={modelId}>{modelId}</option>}</select></label>
          </div>
          <label className="block text-[9px] text-studio-muted">清理说明<textarea value={instruction} onChange={(event) => setInstruction(event.target.value)} rows={2} placeholder="可选；例如：移除右下角字幕并自然补全背景" className="mt-1 w-full resize-none rounded-lg border border-studio-border bg-studio-bg p-1.5 text-[10px] text-studio-text" /></label>
          <div className="flex flex-wrap items-center gap-2 text-[10px] text-studio-muted"><label className="flex items-center gap-1"><input type="checkbox" checked={autoDetect} onChange={(event) => setAutoDetect(event.target.checked)} /> 自动检测目标</label><label className="flex items-center gap-1"><input type="checkbox" checked={useRegion} onChange={(event) => setUseRegion(event.target.checked)} /> 限定区域</label><span className="ml-auto">当前帧 v{shot.generation_recipe?.params?.frame_revision || 1}</span></div>
          {useRegion && <div className="grid grid-cols-4 gap-1.5 rounded-lg border border-studio-border bg-studio-bg/40 p-2 text-[9px] text-studio-muted">{(["x", "y", "width", "height"] as const).map((key) => <label key={key}>{key}<input type="number" min={0} max={1} step={0.01} value={region[key]} onChange={(event) => setRegion((current) => ({ ...current, [key]: Math.min(1, Math.max(0, Number(event.target.value) || 0)) }))} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1 py-1 text-[10px]" /></label>)}</div>}
          <div className="flex flex-wrap items-center gap-1.5"><button type="button" onClick={handleSubmit} disabled={busy || poll.isRunning} className="flex items-center gap-1 rounded-lg bg-studio-accent px-2.5 py-1.5 text-[10px] font-medium text-white hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40">{poll.isRunning ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}{poll.isRunning ? (poll.status || "清理中") : "生成清理预览"}</button><label className="flex items-center gap-1 text-[10px] text-studio-muted"><input type="checkbox" checked={replaceTimeline} onChange={(event) => setReplaceTimeline(event.target.checked)} /> 接受时更新时间线分镜帧</label></div>

          <div className="space-y-1.5 border-t border-studio-border pt-2"><p className="text-[9px] font-semibold uppercase tracking-wider text-studio-muted">Cleanup versions</p>{requests.length === 0 && <p className="text-[10px] text-studio-muted">还没有清理请求。</p>}{requests.map((item) => <div key={item.id} className="rounded-lg border border-studio-border bg-studio-bg/40 p-2 text-[10px]"><div className="flex items-center gap-1.5"><span className="font-medium text-studio-text">{kindLabels[item.kind]}</span><span className={`ml-auto ${statusClass(item.status)}`}>{statusLabels[item.status] || item.status}</span></div><p className="mt-1 line-clamp-2 text-studio-muted">{item.instruction || item.compiled_prompt}</p><p className="mt-1 text-[9px] text-studio-muted">源帧 v{item.source_frame_version} · {item.id}</p>{item.preview_path && <img src={item.preview_path} alt="Cleanup preview" className="mt-1.5 max-h-28 w-full rounded border border-studio-border object-contain" />}{item.error && <p className="mt-1 text-studio-danger">{item.error}</p>}<div className="mt-1.5 flex flex-wrap items-center gap-1.5">{(item.status === "completed" || item.status === "preview_ready") && <button type="button" onClick={() => void handleDecision(item, "accept")} disabled={busy} className="flex items-center gap-1 rounded bg-studio-success/20 px-1.5 py-1 text-[9px] text-studio-success"><Check className="h-3 w-3" /> 接受为新版本</button>}{(item.status === "completed" || item.status === "preview_ready") && <button type="button" onClick={() => void handleDecision(item, "reject")} disabled={busy} className="flex items-center gap-1 rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-danger"><X className="h-3 w-3" /> 拒绝</button>}{item.status === "accepted" && <button type="button" onClick={() => void handleDecision(item, "rollback")} disabled={busy} className="flex items-center gap-1 rounded border border-studio-border px-1.5 py-1 text-[9px] text-studio-muted hover:text-studio-accent"><RotateCcw className="h-3 w-3" /> 回退</button>}</div></div>)}</div>
          {message && <p className="text-[10px] text-studio-success">{message}</p>}{error && <p role="alert" className="text-[10px] text-studio-danger">{error}</p>}
        </>}
      </div>}
    </div>
  );
}
