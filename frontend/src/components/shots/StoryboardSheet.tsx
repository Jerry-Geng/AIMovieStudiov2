"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { RefreshCw, X } from "lucide-react";
import { useStudioLocale } from "@/components/LocaleProvider";
import type { SceneQueueKind, SceneResponse, ShotResponse } from "@/lib/api";
import { filterStoryboardSheetRows, type StoryboardSheetRow, type StoryboardStage } from "@/lib/storyboardSheet";

const stages: Record<StoryboardStage, { zh: string; en: string; color: string }> = {
  planned: { zh: "待建镜头", en: "Not created", color: "text-studio-muted" },
  needs_frame: { zh: "待分镜帧", en: "Needs frame", color: "text-studio-muted" },
  needs_video: { zh: "待视频", en: "Needs video", color: "text-studio-accent" },
  needs_review: { zh: "草稿待审", en: "Draft to review", color: "text-amber-400" },
  ready_for_native: { zh: "可升原生档", en: "Ready for native", color: "text-studio-accent" },
  video_ready: { zh: "已有正式视频", en: "Video available", color: "text-emerald-400" },
};

const shotTypes: Record<string, [string, string]> = {
  establishing: ["交代镜头", "Establishing"],
  wide: ["全景", "Wide"],
  medium: ["中景", "Medium"],
  close_up: ["近景", "Close-up"],
  extreme_close_up: ["特写", "Extreme close-up"],
  over_the_shoulder: ["过肩", "Over the shoulder"],
  subsequent: ["接续镜头", "Subsequent"],
  insert: ["插入镜头", "Insert"],
  pov: ["主观镜头", "POV"],
  aerial: ["航拍", "Aerial"],
  two_shot: ["双人镜头", "Two-shot"],
};

const movements: Record<string, string> = {
  static: "固定", dolly_in: "推近", dolly_out: "拉远", pan_left: "左摇", pan_right: "右摇",
  tilt_up: "上仰", tilt_down: "下俯", crane_up: "升镜", crane_down: "降镜",
  orbit_left: "左环绕", orbit_right: "右环绕", handheld: "手持", zoom_in: "变焦推近",
  zoom_out: "变焦拉远", truck_left: "左移", truck_right: "右移", pedestal_up: "升高",
  pedestal_down: "降低", arc_left: "左弧移", arc_right: "右弧移", shake: "抖动", roll: "滚转",
};

const fieldClass = "rounded-lg border border-studio-border bg-studio-bg px-2.5 py-1.5 text-xs text-studio-text";

export function StoryboardSheet({
  rows, scenes, loading, error, onRefresh, onClose, onOpenShot, onOpenPlan, canRetry, onRetry, retryFeedback,
}: {
  rows: StoryboardSheetRow[];
  scenes: SceneResponse[];
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onClose: () => void;
  onOpenShot: (shot: ShotResponse, inspector: "shot" | "camera") => void;
  onOpenPlan: (sceneId: string, index: number) => void;
  canRetry: (kind: SceneQueueKind) => boolean;
  onRetry: (kind: SceneQueueKind, sceneId: string, shotId: string) => void;
  retryFeedback: { ok: boolean; detail?: string } | null;
}) {
  const zh = useStudioLocale() === "zh-CN";
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [search, setSearch] = useState("");
  const [sceneFilter, setSceneFilter] = useState("all");
  const [stageFilter, setStageFilter] = useState("all");

  useEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  const visibleRows = useMemo(
    () => filterStoryboardSheetRows(rows, { scene: sceneFilter, stage: stageFilter, search }),
    [rows, sceneFilter, search, stageFilter],
  );
  const unassigned = zh ? "未归入场次" : "Unassigned";

  const controlClass = "rounded-lg border border-studio-border px-2.5 py-1.5 text-xs text-studio-muted hover:border-studio-accent/60 hover:text-studio-text";
  const actionClass = "whitespace-nowrap text-xs font-medium text-studio-accent hover:underline";
  return (
    <dialog
      ref={dialogRef}
      data-locale-ignore
      aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
      className="m-auto w-11/12 max-w-6xl overflow-hidden rounded-2xl border border-studio-border bg-studio-panel p-0 text-studio-text shadow-2xl backdrop:bg-black/65"
    >
      <div className="flex max-h-[85vh] flex-col">
        <header className="flex items-center justify-between gap-4 border-b border-studio-border px-5 py-3">
          <h2 id={titleId} className="text-base font-semibold">{zh ? "全剧分镜表" : "Project storyboard sheet"}</h2>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onRefresh} disabled={loading}
              className={controlClass + " disabled:opacity-50"} aria-label={zh ? "刷新" : "Refresh"}>
              <RefreshCw className={"h-4 w-4 " + (loading ? "animate-spin" : "")} />
            </button>
            <button type="button" onClick={onClose} className={controlClass} aria-label={zh ? "关闭" : "Close"}>
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>
        <div className="flex flex-wrap items-center gap-2 border-b border-studio-border px-5 py-3">
          <input autoFocus type="search" value={search} onChange={(event) => setSearch(event.target.value)}
            aria-label={zh ? "搜索镜头" : "Search shots"} placeholder={zh ? "搜索镜头或场次" : "Search shots or scenes"}
            className={fieldClass + " min-w-36 grow"} />
          <select value={sceneFilter} onChange={(event) => setSceneFilter(event.target.value)}
            aria-label={zh ? "按场次筛选" : "Filter by scene"} className={fieldClass + " max-w-52"}>
            <option value="all">{zh ? "全部场次" : "All scenes"}</option>
            {scenes.map((scene) => <option key={scene.id} value={"scene:" + scene.id}>{scene.name}</option>)}
            {rows.some((row) => !row.scene) && <option value="unassigned">{unassigned}</option>}
          </select>
          <select value={stageFilter} onChange={(event) => setStageFilter(event.target.value)}
            aria-label={zh ? "按进度筛选" : "Filter by stage"} className={fieldClass}>
            <option value="all">{zh ? "全部进度" : "All stages"}</option>
            {Object.entries(stages).map(([key, stage]) => <option key={key} value={key}>{zh ? stage.zh : stage.en}</option>)}
            <option value="failed">{zh ? "全剧队列失败" : "Project queue failures"}</option>
          </select>
          <span className="ml-auto whitespace-nowrap px-1 text-xs tabular-nums text-studio-muted" aria-live="polite">
            {visibleRows.length} / {rows.length} {zh ? "镜" : "shots"}
          </span>
        </div>
        {error && <p role="alert" className="px-5 py-3 text-xs text-studio-danger">
          {zh ? "读取镜头失败" : "Could not load shots"} · {error}
        </p>}
        {retryFeedback && (
          <p role={retryFeedback.ok ? "status" : "alert"}
            className={"border-b border-studio-border px-5 py-2 text-xs " + (retryFeedback.ok ? "text-studio-accent" : "text-studio-danger")}>
            {retryFeedback.ok ? (zh ? "已重新排队此镜头" : "Shot queued for retry")
              : ((zh ? "无法重试镜头" : "Could not retry shot") + " · " + retryFeedback.detail)}
          </p>
        )}
        {visibleRows.length ? (
          <div className="min-h-0 overflow-auto">
            <table className="w-full min-w-[44rem] border-separate border-spacing-0 text-left text-xs">
              <thead className="sticky top-0 z-10 bg-studio-panel text-studio-muted">
                <tr>
                  {[zh ? "场次" : "Scene", zh ? "镜头" : "Shot", zh ? "景别 / 运镜" : "Framing / movement",
                    zh ? "计划时长" : "Planned time", zh ? "进度" : "Stage", zh ? "操作" : "Actions"].map((heading) =>
                    <th key={heading} scope="col" className="border-b border-studio-border px-3 py-2 font-medium first:pl-5">{heading}</th>
                  )}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((row) => {
                  const stage = stages[row.stage];
                  const shotType = shotTypes[row.shotType]?.[zh ? 0 : 1] ?? row.shotType.replace(/_/g, " ");
                  const movement = row.cameraMovement && (zh && movements[row.cameraMovement] || row.cameraMovement.replace(/_/g, " "));
                  const shot = row.shot;
                  const sceneId = row.scene?.id;
                  const planIndex = row.planIndex;
                  const openPlan = sceneId && planIndex !== null
                    ? () => onOpenPlan(sceneId, planIndex)
                    : null;
                  return (
                    <tr key={row.key} className="align-top hover:bg-studio-bg/40">
                      <td className="max-w-44 border-b border-studio-border/60 py-3 pl-5 pr-3 text-studio-muted">
                        <span className="line-clamp-2" title={row.scene?.name}>{row.scene?.name || unassigned}</span>
                      </td>
                      <td className="max-w-xs border-b border-studio-border/60 px-3 py-3">
                        <div className="font-medium">{row.name || (zh ? "未命名镜头" : "Untitled shot")}</div>
                        {row.description && <p className="mt-0.5 line-clamp-2 text-studio-muted" title={row.description}>{row.description}</p>}
                      </td>
                      <td className="border-b border-studio-border/60 px-3 py-3 text-studio-muted">
                        {shotType || "—"}{movement && <div>{movement}</div>}
                      </td>
                      <td className="whitespace-nowrap border-b border-studio-border/60 px-3 py-3 tabular-nums text-studio-muted">
                        {row.plannedSeconds !== null ? row.plannedSeconds + (zh ? " 秒" : " s") : "—"}
                      </td>
                      <td className="whitespace-nowrap border-b border-studio-border/60 px-3 py-3">
                        <div className={stage.color}>{zh ? stage.zh : stage.en}</div>
                        {row.queue.map((item) => <div key={item.kind}
                          className={item.active ? "text-studio-accent" : "text-studio-danger"} title={item.error}>
                          {item.kind === "frame" ? (zh ? "分镜帧" : "Frame") : (zh ? "视频" : "Video")}
                          {item.active ? (zh ? "生成中" : " running") : (zh ? "队列失败" : " queue failed")}
                        </div>)}
                      </td>
                      <td className="border-b border-studio-border/60 px-3 py-3 pr-5">
                        <div className="flex flex-wrap gap-x-3 gap-y-1">
                          {shot && <button type="button" className={actionClass} onClick={() => onOpenShot(shot, "shot")}>
                            {zh ? "镜头" : "Shot"}
                          </button>}
                          {shot && (row.stage !== "needs_frame" || row.queue.some((item) => item.kind === "video")) &&
                            <button type="button" className={actionClass} onClick={() => onOpenShot(shot, "camera")}>
                              {row.stage === "needs_review" ? (zh ? "审核" : "Review") : (zh ? "相机" : "Camera")}
                            </button>}
                          {openPlan && <button type="button" className={actionClass} onClick={openPlan}>
                            {zh ? "计划" : "Plan"}
                          </button>}
                          {shot && sceneId && row.queue.filter((item) => !item.active).map(({ kind }) => (
                            <button key={kind} type="button" className={actionClass + " disabled:opacity-40"}
                              disabled={!canRetry(kind)} onClick={() => onRetry(kind, sceneId, shot.id)}
                              title={zh ? "仅重试此镜头，沿用原批次设置" : "Retry this shot with the original batch settings"}>
                              {kind === "video" ? (zh ? "重试视频" : "Retry video") : (zh ? "重试分镜帧" : "Retry frame")}
                            </button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : !error ? (
          <p className="px-5 py-8 text-center text-xs text-studio-muted">
            {loading ? (zh ? "正在读取镜头…" : "Loading shots…")
              : rows.length ? (zh ? "没有符合筛选条件的镜头" : "No shots match these filters")
                : (zh ? "还没有分镜计划或镜头" : "No storyboard entries or shots yet")}
          </p>
        ) : null}
      </div>
    </dialog>
  );
}
