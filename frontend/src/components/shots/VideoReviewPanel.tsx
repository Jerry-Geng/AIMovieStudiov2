"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  attachVideoReviewSource,
  buildVideoRetakePrompt,
  checkShotVideoStatus,
  commitVideoReviewRetake,
  fetchVideoReview,
  retakeVideo,
  saveVideoReview,
  selectVideoTake,
  type ShotResponse,
  type VideoReviewMarker,
  type VideoReviewMarkerCategory,
  type VideoReviewRecord,
  uploadVideoAsset,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";
import { useGenerationPolling } from "@/lib/useGenerationPolling";
import {
  ChevronDown,
  ChevronRight,
  Film,
  Loader2,
  Paperclip,
  RotateCcw,
  Save,
  SkipBack,
  SkipForward,
  Sparkles,
  Tag,
  Upload,
} from "lucide-react";

const categoryLabels: Record<VideoReviewMarkerCategory, string> = {
  motion: "运动",
  identity: "一致性",
  face: "脸部",
  hands: "手部",
  background: "背景",
  lighting: "光照",
  audio: "音频",
  other: "其他",
};

function rounded(value: number) {
  return Math.round(value * 100) / 100;
}

interface VideoReviewPanelProps {
  shot: ShotResponse;
  projectId: string;
  onRefresh: () => Promise<void>;
}

export function VideoReviewPanel({ shot, projectId, onRefresh }: VideoReviewPanelProps) {
  const { selectedVideoDriver } = useStudioStore();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [show, setShow] = useState(false);
  const [selectedTakeId, setSelectedTakeId] = useState<string>(
    (shot.video_takes || []).find((take) => take.selected)?.id || shot.video_takes?.[0]?.id || "",
  );
  const [review, setReview] = useState<VideoReviewRecord | null>(null);
  const [markers, setMarkers] = useState<VideoReviewMarker[]>([]);
  const [category, setCategory] = useState<VideoReviewMarkerCategory>("other");
  const [note, setNote] = useState("");
  const [reviewNotes, setReviewNotes] = useState("");
  const [fps, setFps] = useState(24);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [retakeStart, setRetakeStart] = useState(0);
  const [retakeEnd, setRetakeEnd] = useState(2);
  const [retakePrompt, setRetakePrompt] = useState("");
  const [instruction, setInstruction] = useState("");
  const [loadingReview, setLoadingReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const poll = useGenerationPolling();

  const takes = useMemo(() => shot.video_takes || [], [shot.video_takes]);
  const selectedTake = takes.find((take) => take.id === selectedTakeId) || takes.find((take) => take.selected) || takes[0];
  const sourcePath = selectedTake?.path || shot.video_clip_path || "";
  const retakeModel = selectedTake?.model_id || selectedVideoDriver;

  useEffect(() => {
    const current = takes.find((take) => take.id === selectedTakeId);
    if (!current && takes[0]) setSelectedTakeId(takes[0].id);
  }, [shot.id, takes, selectedTakeId]);

  const loadReview = async (takeId = selectedTakeId) => {
    if (!takeId) return;
    setLoadingReview(true);
    setError(null);
    try {
      const payload = await fetchVideoReview(projectId, shot.id);
      const latest = payload.reviews
        .filter((item) => item.take_id === takeId)
        .sort((a, b) => b.revision - a.revision)[0] || null;
      setReview(latest);
      setMarkers(latest?.markers || []);
      setReviewNotes(latest?.notes || "");
      setRetakePrompt(latest?.retake_prompt || "");
      if (latest?.markers?.length) {
        const times = latest.markers.map((marker) => marker.time_seconds);
        setRetakeStart(Math.max(0, rounded(Math.min(...times) - 0.5)));
        setRetakeEnd(rounded(Math.max(...times) + 0.5));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load video review");
    } finally {
      setLoadingReview(false);
    }
  };

  useEffect(() => {
    if (show) void loadReview();
    // The panel intentionally reloads only when opened or when the shot changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, shot.id, selectedTakeId]);

  const seekTo = (time: number) => {
    const next = Math.max(0, Math.min(duration || Number.MAX_SAFE_INTEGER, time));
    if (videoRef.current) videoRef.current.currentTime = next;
    setCurrentTime(next);
  };

  const addMarker = () => {
    const marker: VideoReviewMarker = {
      id: `local_marker_${Date.now()}`,
      frame_index: Math.max(0, Math.round(currentTime * fps)),
      time_seconds: rounded(currentTime),
      category,
      note: note.trim(),
    };
    if (!marker.note) {
      setError("先填写当前帧的问题描述");
      return;
    }
    const nextMarkers = [...markers, marker].sort((a, b) => a.time_seconds - b.time_seconds);
    setMarkers(nextMarkers);
    const times = nextMarkers.map((item) => item.time_seconds);
    setRetakeStart(Math.max(0, rounded(Math.min(...times) - 0.5)));
    setRetakeEnd(rounded(Math.max(...times) + 0.5));
    setNote("");
    setMessage(`已标记第 ${marker.frame_index} 帧`);
    setError(null);
  };

  const saveReview = async (): Promise<VideoReviewRecord> => {
    if (!selectedTake || !sourcePath) throw new Error("当前镜头没有可审核的视频 take");
    const saved = await saveVideoReview(projectId, shot.id, {
      review_id: review?.id,
      take_id: selectedTake.id,
      source_path: sourcePath,
      markers,
      notes: reviewNotes,
      expected_revision: review?.revision,
    });
    setReview(saved);
    setMarkers(saved.markers || []);
    setRetakePrompt(saved.retake_prompt || "");
    return saved;
  };

  const handleSaveReview = async () => {
    setBusy(true);
    setError(null);
    try {
      await saveReview();
      setMessage("帧标记和来源关系已保存");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存审核标记失败");
    } finally {
      setBusy(false);
    }
  };

  const handleBuildPrompt = async () => {
    setBusy(true);
    setError(null);
    try {
      const currentReview = review || await saveReview();
      const built = await buildVideoRetakePrompt(projectId, shot.id, currentReview.id, instruction);
      setRetakePrompt(built.prompt);
      setMessage("已根据标记生成重拍提示词");
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成重拍提示词失败");
    } finally {
      setBusy(false);
    }
  };

  const handleUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const uploaded = await uploadVideoAsset(file, projectId);
      await attachVideoReviewSource(projectId, shot.id, uploaded.video_url, file.name);
      await onRefresh();
      setMessage("视频已作为新的审核源加入当前镜头");
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传视频失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRetake = async () => {
    if (!selectedTake || !sourcePath || !retakePrompt.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const activeTake = takes.find((take) => take.selected);
      if (activeTake && activeTake.id !== selectedTake.id) {
        await selectVideoTake(projectId, shot.id, selectedTake.id);
      }
      const currentReview = review || await saveReview();
      const prompt = retakePrompt.trim();
      if (!currentReview.retake_prompt || currentReview.retake_prompt !== prompt) {
        const built = await buildVideoRetakePrompt(projectId, shot.id, currentReview.id, prompt);
        setRetakePrompt(built.prompt);
      }
      const response = await retakeVideo(
        projectId,
        shot.id,
        retakeStart,
        retakeEnd,
        prompt,
        retakeModel,
      );
      if (response.status === "failed" || !response.job_id || !response.take_id) {
        throw new Error(response.error_message || "Retake submission failed");
      }
      const replacementTakeId = response.take_id;
      poll.startPolling(
        () => checkShotVideoStatus(response.job_id, retakeModel),
        async () => {
          await commitVideoReviewRetake(projectId, shot.id, currentReview.id, replacementTakeId, true);
          await onRefresh();
          setMessage("重拍片段已生成，并替换时间线中跟随原 take 的片段");
          setBusy(false);
        },
        { intervalMs: 3000, jobId: response.job_id },
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "片段重拍失败");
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
          <Film className="h-3.5 w-3.5 text-studio-accent" /> Frame Review & Retake
        </h3>
        <button
          type="button"
          onClick={() => setShow((value) => !value)}
          className="rounded-lg p-1 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-accent"
          aria-label={show ? "Collapse video review" : "Open video review"}
        >
          {show ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </button>
      </div>
      {!show && <p className="mt-1 text-[10px] text-studio-muted">逐帧查看、标记问题帧，并将重拍片段替换回原时间线位置。</p>}

      {show && (
        <div className="mt-3 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedTakeId}
              onChange={(event) => {
                setSelectedTakeId(event.target.value);
                setReview(null);
                setMarkers([]);
                setRetakePrompt("");
              }}
              className="min-w-0 flex-1 rounded-lg border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text"
              aria-label="Video review source"
            >
              {takes.map((take) => <option key={take.id} value={take.id}>{take.id}{take.selected ? " (active)" : ""}</option>)}
            </select>
            <label className="flex cursor-pointer items-center gap-1 rounded-lg border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:text-studio-text">
              <Upload className="h-3 w-3" /> Upload
              <input type="file" accept="video/*" className="hidden" onChange={handleUpload} disabled={busy} />
            </label>
          </div>

          {sourcePath ? (
            <div className="overflow-hidden rounded-lg border border-studio-border bg-black">
              <video
                ref={videoRef}
                src={sourcePath}
                controls
                className="max-h-72 w-full object-contain"
                onLoadedMetadata={(event) => {
                  const value = event.currentTarget.duration;
                  setDuration(Number.isFinite(value) ? value : 0);
                  if (value > 0 && retakeEnd === 2) setRetakeEnd(Math.min(2, rounded(value)));
                }}
                onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
              />
            </div>
          ) : (
            <p className="rounded-lg border border-dashed border-studio-border p-4 text-center text-[10px] text-studio-muted">先选择或上传一个视频片段。</p>
          )}

          <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-studio-muted">
            <button type="button" onClick={() => seekTo(currentTime - 1 / fps)} className="rounded border border-studio-border p-1 hover:text-studio-text" title="Previous frame"><SkipBack className="h-3 w-3" /></button>
            <button type="button" onClick={() => seekTo(currentTime + 1 / fps)} className="rounded border border-studio-border p-1 hover:text-studio-text" title="Next frame"><SkipForward className="h-3 w-3" /></button>
            <span className="tabular-nums">{currentTime.toFixed(2)}s / {duration ? duration.toFixed(2) : "—"}s</span>
            <label className="ml-auto flex items-center gap-1">FPS
              <input type="number" min={1} max={120} value={fps} onChange={(event) => setFps(Math.max(1, Number(event.target.value) || 24))} className="w-12 rounded border border-studio-border bg-studio-bg px-1 py-0.5 text-[10px]" />
            </label>
          </div>

          <div className="flex flex-wrap items-end gap-1.5 rounded-lg border border-studio-border bg-studio-bg/40 p-2">
            <label className="flex min-w-[90px] flex-1 flex-col gap-1 text-[9px] text-studio-muted">Category
              <select value={category} onChange={(event) => setCategory(event.target.value as VideoReviewMarkerCategory)} className="rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px] text-studio-text">
                {Object.entries(categoryLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label>
            <label className="min-w-[180px] flex-[3] text-[9px] text-studio-muted">Frame issue
              <input value={note} onChange={(event) => setNote(event.target.value)} placeholder="Describe what to fix at this frame" className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px] text-studio-text" />
            </label>
            <button type="button" onClick={addMarker} disabled={!sourcePath} className="flex items-center gap-1 rounded-lg bg-studio-accent px-2 py-1.5 text-[10px] text-white disabled:opacity-40"><Tag className="h-3 w-3" /> Mark frame</button>
          </div>

          {markers.length > 0 && (
            <div className="space-y-1">
              {markers.map((marker, index) => (
                <div key={marker.id || `${marker.frame_index}:${index}`} className="flex items-center gap-1.5 rounded border border-studio-border px-2 py-1 text-[10px]">
                  <button type="button" onClick={() => seekTo(marker.time_seconds)} className="tabular-nums text-studio-accent hover:underline">{marker.time_seconds.toFixed(2)}s</button>
                  <span className="rounded bg-studio-border px-1 text-[9px] text-studio-muted">{categoryLabels[marker.category]}</span>
                  <span className="min-w-0 flex-1 truncate text-studio-text">{marker.note}</span>
                  <button type="button" onClick={() => setMarkers((items) => items.filter((item) => item.id !== marker.id))} className="text-studio-muted hover:text-studio-danger">×</button>
                </div>
              ))}
            </div>
          )}

          <label className="block text-[9px] text-studio-muted">Review notes
            <textarea value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} rows={2} className="mt-1 w-full resize-none rounded-lg border border-studio-border bg-studio-bg p-1.5 text-[10px] text-studio-text" />
          </label>
          <div className="flex flex-wrap gap-1.5">
            <button type="button" onClick={handleSaveReview} disabled={busy || loadingReview || !selectedTake} className="flex items-center gap-1 rounded-lg border border-studio-border px-2.5 py-1.5 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40"><Save className="h-3 w-3" /> Save markers</button>
            <input value={instruction} onChange={(event) => setInstruction(event.target.value)} placeholder="Optional retake direction" className="min-w-[170px] flex-1 rounded-lg border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text" />
            <button type="button" onClick={handleBuildPrompt} disabled={busy || markers.length === 0} className="flex items-center gap-1 rounded-lg border border-studio-border px-2.5 py-1.5 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40"><Sparkles className="h-3 w-3" /> Build prompt</button>
          </div>
          <textarea value={retakePrompt} onChange={(event) => setRetakePrompt(event.target.value)} rows={3} placeholder="Generated retake prompt" className="w-full resize-none rounded-lg border border-studio-border bg-studio-bg p-1.5 text-[10px] text-studio-text" />
          <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-studio-muted">
            <label>Start <input type="number" min={0} max={Math.max(0, retakeEnd - 0.1)} step={0.1} value={retakeStart} onChange={(event) => setRetakeStart(Number(event.target.value) || 0)} className="ml-1 w-16 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px]" /></label>
            <label>End <input type="number" min={retakeStart + 0.1} step={0.1} value={retakeEnd} onChange={(event) => setRetakeEnd(Number(event.target.value) || retakeStart + 0.1)} className="ml-1 w-16 rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px]" /></label>
            <button type="button" onClick={handleRetake} disabled={busy || poll.isRunning || !retakePrompt.trim() || !selectedTake} className="ml-auto flex items-center gap-1 rounded-lg bg-studio-accent px-2.5 py-1.5 text-[10px] font-medium text-white hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40">
              {poll.isRunning ? <Loader2 className="h-3 w-3 animate-spin" /> : <RotateCcw className="h-3 w-3" />}
              {poll.isRunning ? (poll.status || "Processing...") : "Retake & replace"}
            </button>
          </div>
          <p className="flex items-center gap-1 text-[9px] text-studio-muted"><Paperclip className="h-3 w-3" /> Replacement updates only timeline clips that follow the reviewed take; pinned clips keep their original source.</p>
          {loadingReview && <p className="flex items-center gap-1 text-[10px] text-studio-muted"><Loader2 className="h-3 w-3 animate-spin" /> Loading review metadata...</p>}
          {message && <p className="text-[10px] text-studio-success">{message}</p>}
          {error && <p role="alert" className="text-[10px] text-studio-danger">{error}</p>}
        </div>
      )}
    </div>
  );
}
