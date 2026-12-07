"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Film, Loader2, Play } from "lucide-react";
import { useStudioLocale } from "@/components/LocaleProvider";
import {
  checkShotVideoStatus,
  generateShotVideo,
  type DriverInfo,
  type ShotResponse,
} from "@/lib/api";
import { useGenerationPolling } from "@/lib/useGenerationPolling";
import { useStudioStore } from "@/lib/store";
import { ModelSelector } from "../shared/ModelSelector";

type ResolutionTier = "native" | "fast";

interface ShotVideoGeneratePanelProps {
  shot: ShotResponse;
  projectId: string;
  prompt: string;
  referenceImagePaths: string[];
  onRefresh: () => Promise<void>;
}

function supportedResolutionTiers(driver?: DriverInfo): ResolutionTier[] {
  const tiers = driver?.resolution_tiers || ["native"];
  const supported = tiers.filter((tier): tier is ResolutionTier => tier === "native" || tier === "fast");
  return supported.length > 0 ? supported : ["native"];
}

export function ShotVideoGeneratePanel({
  shot,
  projectId,
  prompt,
  referenceImagePaths,
  onRefresh,
}: ShotVideoGeneratePanelProps) {
  const zh = useStudioLocale() === "zh-CN";
  const { videoDrivers, selectedVideoDriver, setSelectedVideoDriver } = useStudioStore();
  const [show, setShow] = useState(false);
  const [motionPrompt, setMotionPrompt] = useState(
    shot.description || prompt || shot.name,
  );
  const [durationSeconds, setDurationSeconds] = useState(5);
  const [resolutionTier, setResolutionTier] = useState<ResolutionTier>("native");
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const submissionRef = useRef(false);
  const poll = useGenerationPolling();

  const availableDrivers = useMemo(
    () => videoDrivers.filter((driver) => driver.supported_features?.includes("image_to_video")),
    [videoDrivers],
  );
  const selectedDriver = availableDrivers.find((driver) => driver.driver_id === selectedVideoDriver)
    || availableDrivers[0];
  const resolutionOptions = useMemo(
    () => supportedResolutionTiers(selectedDriver),
    [selectedDriver?.driver_id, selectedDriver?.resolution_tiers],
  );
  const activeResolution = resolutionOptions.includes(resolutionTier)
    ? resolutionTier
    : resolutionOptions[0];
  const maxDuration = selectedDriver?.max_duration_seconds || 15;
  const extraReferencePaths = useMemo(
    () => [...new Set(referenceImagePaths.filter((path) => path && path !== shot.frame_image_path))],
    [referenceImagePaths, shot.frame_image_path],
  );
  const busy = submitting || poll.isRunning;
  const existingTakeCount = shot.video_takes?.length || 0;

  useEffect(() => {
    setMotionPrompt(shot.description || prompt || shot.name);
    setMessage(null);
  }, [shot.id]);

  useEffect(() => {
    setDurationSeconds((current) => Math.min(maxDuration, Math.max(1, current)));
    if (!resolutionOptions.includes(resolutionTier)) {
      setResolutionTier(resolutionOptions[0]);
    }
  }, [maxDuration, resolutionOptions, resolutionTier]);

  const handleGenerate = async () => {
    if (submissionRef.current || busy || !shot.frame_image_path || !selectedDriver) return;
    const resolvedPrompt = motionPrompt.trim() || prompt.trim() || shot.name;
    submissionRef.current = true;
    setSubmitting(true);
    setMessage(null);
    poll.setError(null);

    try {
      const response = await generateShotVideo({
        project_id: projectId,
        shot_id: shot.id,
        prompt: resolvedPrompt,
        model_id: selectedDriver.driver_id,
        mode: "i2v",
        duration_seconds: durationSeconds,
        resolution: activeResolution,
        first_frame_path: shot.frame_image_path,
        reference_image_paths: extraReferencePaths,
      });
      if (response.status === "failed") {
        poll.setError(response.error_message || (zh ? "视频生成失败" : "Video generation failed"));
        return;
      }
      if (!response.job_id) {
        poll.setError(zh ? "视频任务没有返回任务编号" : "Video job returned no job id");
        return;
      }

      useStudioStore.getState().addActiveFrameJob({
        job_id: response.job_id,
        model_id: selectedDriver.driver_id,
        shot_id: shot.id,
        on_complete: "refresh_shots",
      });
      poll.startPolling(
        () => checkShotVideoStatus(response.job_id!, selectedDriver.driver_id),
        async () => {
          await onRefresh();
          setMessage(zh ? "视频已生成，可在下方审核" : "Video generated. Review it below.");
        },
        { intervalMs: 3000, jobId: response.job_id },
      );
    } catch (error) {
      poll.setError(error instanceof Error ? error.message : (zh ? "视频生成失败" : "Video generation failed"));
    } finally {
      submissionRef.current = false;
      setSubmitting(false);
    }
  };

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
        <div className="flex min-w-0 items-center gap-1.5">
          <Film className="h-3.5 w-3.5 shrink-0 text-studio-accent" />
          <h3 className="truncate text-xs font-semibold">{zh ? "生成当前镜头视频" : "Generate Shot Video"}</h3>
          {existingTakeCount > 0 && (
            <span className="shrink-0 text-[9px] text-studio-muted">
              {zh ? `${existingTakeCount} 个 take` : `${existingTakeCount} take${existingTakeCount === 1 ? "" : "s"}`}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => setShow((value) => !value)}
          className="rounded-lg p-1 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-accent"
          aria-label={show ? (zh ? "收起视频生成" : "Collapse video generation") : (zh ? "展开视频生成" : "Open video generation")}
        >
          {show ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>
      </div>

      {show && (
        <div className="mt-2 space-y-2 animate-fade-in">
          <p className="text-[10px] leading-relaxed text-studio-muted">
            {zh
              ? "以当前分镜图作为首帧生成视频；重新生成会新增一个视频 take，不覆盖已有结果。"
              : "Generate an image-to-video take from the current storyboard frame. New generations are saved as additional takes."}
          </p>

          <textarea
            value={motionPrompt}
            onChange={(event) => setMotionPrompt(event.target.value)}
            rows={2}
            placeholder={zh ? "描述镜头中的动作和运镜……" : "Describe motion and camera movement..."}
            className="w-full resize-none rounded-lg border border-studio-border bg-studio-bg p-2 text-xs focus:border-studio-accent focus:outline-none"
          />

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_auto_auto] sm:items-end">
            <label className="min-w-0 text-[10px] text-studio-muted">
              <span className="mb-1 block">{zh ? "视频模型" : "Video model"}</span>
              <ModelSelector
                drivers={videoDrivers}
                value={selectedVideoDriver}
                onChange={setSelectedVideoDriver}
                filterFn={(driver) => driver.supported_features?.includes("image_to_video")}
                requirements={{ minDurationSeconds: durationSeconds }}
                compact
                showBadges
                disabled={busy}
              />
            </label>
            <label className="text-[10px] text-studio-muted">
              <span className="mb-1 block">{zh ? "时长（秒）" : "Duration (s)"}</span>
              <input
                type="number"
                min={1}
                max={maxDuration}
                step={0.5}
                value={durationSeconds}
                onChange={(event) => {
                  const value = event.target.valueAsNumber;
                  if (Number.isFinite(value)) setDurationSeconds(Math.min(maxDuration, Math.max(1, value)));
                }}
                disabled={busy || !selectedDriver}
                className="w-20 rounded-lg border border-studio-border bg-studio-bg px-2 py-1 text-xs text-studio-text disabled:opacity-50"
              />
            </label>
            {resolutionOptions.length > 1 && (
              <label className="text-[10px] text-studio-muted">
                <span className="mb-1 block">{zh ? "档位" : "Tier"}</span>
                <select
                  value={activeResolution}
                  onChange={(event) => setResolutionTier(event.target.value as ResolutionTier)}
                  disabled={busy}
                  className="rounded-lg border border-studio-border bg-studio-bg px-2 py-1.5 text-xs text-studio-text disabled:opacity-50"
                >
                  {resolutionOptions.map((tier) => (
                    <option key={tier} value={tier}>{tier === "fast" ? (zh ? "快速草稿" : "Fast draft") : (zh ? "原生" : "Native")}</option>
                  ))}
                </select>
              </label>
            )}
          </div>

          <p className="text-[10px] text-studio-muted">
            {zh ? `首帧：当前分镜图 · 额外参考：${extraReferencePaths.length} 张` : `First frame: current storyboard · Extra references: ${extraReferencePaths.length}`}
          </p>

          {!selectedDriver && (
            <p className="rounded-lg border border-amber-400/30 bg-amber-400/10 p-2 text-[10px] text-amber-300">
              {zh ? "没有可用的图生视频模型。请先在设置中检查视频驱动。" : "No image-to-video model is available. Check the video drivers in Settings."}
            </p>
          )}

          <button
            type="button"
            onClick={() => void handleGenerate()}
            disabled={busy || !shot.frame_image_path || !selectedDriver}
            className="flex items-center gap-1.5 rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white transition-all hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {busy ? (poll.status || (zh ? "处理中…" : "Processing...")) : (zh ? "生成当前镜头视频" : "Generate Shot Video")}
            {busy && <span className="text-[9px] opacity-70">({poll.elapsedDisplay})</span>}
          </button>
          {message && <p className="text-[10px] text-studio-success">{message}</p>}
          {poll.error && <p className="rounded-lg bg-studio-danger/10 p-1.5 text-[10px] text-studio-danger">{poll.error}</p>}
        </div>
      )}

      {!show && (
        <p className="mt-1 text-[10px] text-studio-muted">
          {zh ? "以当前分镜图生成单独的视频 take。" : "Generate an individual video take from this frame."}
        </p>
      )}
    </div>
  );
}
