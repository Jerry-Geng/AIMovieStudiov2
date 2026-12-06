"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CircleHelp,
  GraduationCap,
  Lightbulb,
  RotateCcw,
  X,
} from "lucide-react";
import type { SceneResponse, ShotResponse } from "@/lib/api";

type GuideStep = "import" | "drafts" | "select-shot" | "frame" | "video" | "timeline";

const GUIDE_STEPS: GuideStep[] = ["import", "drafts", "select-shot", "frame", "video", "timeline"];

interface WorkflowGuideProps {
  projectId: string;
  scenes: SceneResponse[];
  shots: ShotResponse[];
  selectedShotId: string | null;
  screenplayImportOpen: boolean;
  timelineDockOpen: boolean;
  onOpenImport: () => void;
  onOpenFirstShot: () => void;
  onOpenVideoQueue: () => void;
  onOpenTimeline: () => void;
}

function hasScriptBreakdown(scenes: SceneResponse[]) {
  return scenes.some((scene) => Array.isArray(scene.script_breakdown) && scene.script_breakdown.length > 0);
}

function hasVideo(shot: ShotResponse) {
  const candidate = shot as ShotResponse & { video_takes?: unknown[] };
  return Boolean(shot.video_clip_path) || (Array.isArray(candidate.video_takes) && candidate.video_takes.length > 0);
}

function stateIndex({
  scenes,
  shots,
  selectedShotId,
  timelineDockOpen,
}: Pick<WorkflowGuideProps, "scenes" | "shots" | "selectedShotId" | "timelineDockOpen">) {
  if (scenes.length === 0) return 0;
  if (hasScriptBreakdown(scenes) && shots.length === 0) return 1;
  const selectedShot = shots.find((shot) => shot.id === selectedShotId);
  if (!selectedShot) return 2;
  if (!selectedShot.frame_image_path) return 3;
  if (!shots.some(hasVideo)) return 4;
  if (!timelineDockOpen) return 5;
  return GUIDE_STEPS.length;
}

function targetForStep(step: GuideStep, screenplayImportOpen: boolean, hasScript: boolean) {
  if (step === "import") return screenplayImportOpen ? "screenplay-upload" : "screenplay-import";
  if (step === "drafts") return hasScript ? "create-drafts" : "new-shot";
  if (step === "select-shot") return "first-shot";
  if (step === "frame") return "generate-frame";
  if (step === "video") return "generate-video";
  return "timeline-toggle";
}

function stepLabel(step: GuideStep) {
  if (step === "import") return "导入剧本";
  if (step === "drafts") return "创建生产分镜";
  if (step === "select-shot") return "选择第一镜";
  if (step === "frame") return "生成首帧";
  if (step === "video") return "生成视频";
  return "进入时间线";
}

export function WorkflowGuide({
  projectId,
  scenes,
  shots,
  selectedShotId,
  screenplayImportOpen,
  timelineDockOpen,
  onOpenImport,
  onOpenFirstShot,
  onOpenVideoQueue,
  onOpenTimeline,
}: WorkflowGuideProps) {
  const storageKey = `ai-movie-studio:workflow-guide:v2:${projectId}`;
  const [open, setOpen] = useState(false);
  const [intro, setIntro] = useState(false);
  const [ready, setReady] = useState(false);
  const [manualIndex, setManualIndex] = useState<number | null>(null);
  const [targetRect, setTargetRect] = useState<DOMRect | null>(null);

  useEffect(() => {
    try {
      const dismissed = window.localStorage.getItem(storageKey) === "dismissed";
      setOpen(!dismissed);
      setIntro(!dismissed);
    } catch {
      setOpen(true);
      setIntro(true);
    }
    setReady(true);
  }, [storageKey]);

  const dataIndex = useMemo(
    () => stateIndex({ scenes, shots, selectedShotId, timelineDockOpen }),
    [scenes, shots, selectedShotId, timelineDockOpen],
  );
  const currentIndex = Math.min(manualIndex ?? dataIndex, GUIDE_STEPS.length);
  const currentStep = currentIndex < GUIDE_STEPS.length ? GUIDE_STEPS[currentIndex] : null;
  const hasScript = useMemo(() => hasScriptBreakdown(scenes), [scenes]);
  const targetName = currentStep ? targetForStep(currentStep, screenplayImportOpen, hasScript) : null;

  const focusTarget = useCallback(() => {
    if (!targetName) return false;
    const target = document.querySelector<HTMLElement>(`[data-guide="${targetName}"]`);
    if (!target) return false;
    target.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
    if (typeof target.focus === "function") target.focus({ preventScroll: true });
    return true;
  }, [targetName]);

  useEffect(() => {
    if (!open || intro || !targetName) {
      setTargetRect(null);
      return;
    }

    let firstUpdate = true;
    let observer: ResizeObserver | null = null;
    let retryTimer: number | null = null;
    const update = () => {
      const target = document.querySelector<HTMLElement>(`[data-guide="${targetName}"]`);
      if (!target) {
        setTargetRect(null);
        retryTimer = window.setTimeout(update, 180);
        return;
      }
      if (firstUpdate) {
        firstUpdate = false;
        target.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      }
      setTargetRect(target.getBoundingClientRect());
      observer?.disconnect();
      observer = new ResizeObserver(() => setTargetRect(target.getBoundingClientRect()));
      observer.observe(target);
    };
    const onViewportChange = () => update();

    update();
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      observer?.disconnect();
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [currentIndex, intro, open, targetName]);

  const close = () => {
    setOpen(false);
    try {
      window.localStorage.setItem(storageKey, "dismissed");
    } catch {
      // The floating button remains available for this session.
    }
  };

  const reopen = () => {
    setOpen(true);
    setIntro(false);
    setManualIndex(null);
    try {
      window.localStorage.removeItem(storageKey);
    } catch {
      // Ignore storage restrictions.
    }
  };

  const restart = () => {
    setOpen(true);
    setIntro(true);
    setManualIndex(0);
    try {
      window.localStorage.removeItem(storageKey);
    } catch {
      // Ignore storage restrictions.
    }
  };

  const createDraftShots = () => {
    const target = document.querySelector<HTMLElement>('[data-guide="create-drafts"]');
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    window.setTimeout(() => target.click(), 180);
  };

  const runAction = () => {
    if (!currentStep) return;
    if (currentStep === "import") {
      if (screenplayImportOpen) focusTarget();
      else onOpenImport();
    } else if (currentStep === "drafts") {
      if (hasScript) createDraftShots();
      else focusTarget();
    } else if (currentStep === "select-shot") {
      onOpenFirstShot();
    } else if (currentStep === "frame") {
      if (selectedShotId) focusTarget();
      else onOpenFirstShot();
    } else if (currentStep === "video") {
      onOpenVideoQueue();
      window.setTimeout(focusTarget, 220);
    } else {
      onOpenTimeline();
      window.setTimeout(focusTarget, 220);
    }
  };

  const details: Record<GuideStep, { title: string; body: string; action: string; done: string }> = {
    import: {
      title: "第一步：导入剧本",
      body: "导入 Fountain 或 Final Draft 文件。导入只建立场景和剧本镜头，不会立即消耗显卡生成图片。",
      action: screenplayImportOpen ? "定位上传区域" : "打开剧本导入",
      done: "项目中出现至少一个场景",
    },
    drafts: {
      title: "第二步：把剧本镜头变成生产分镜",
      body: hasScript
        ? "剧本镜头是文字计划，生产分镜才可以绑定角色、场景和参考图。这个按钮只创建草稿，不会生成图片。"
        : "当前项目没有剧本拆分。先在左侧选中一个场景，再新建第一张生产分镜；它同样不会立即生成图片。",
      action: hasScript ? "创建草稿分镜" : "定位新建镜头",
      done: "右侧出现可生成的分镜卡片",
    },
    "select-shot": {
      title: "第三步：打开一张分镜",
      body: "先选一张分镜。右侧 Inspector 是这张镜头的控制台，提示词、参考素材和模型都在这里。",
      action: "打开第一张分镜",
      done: "第一张分镜被选中，右侧 Inspector 展开",
    },
    frame: {
      title: "第四步：生成分镜首帧",
      body: "先检查参考素材和模型。含参考图时必须使用支持 image-to-image 的模型，系统会优先选择 Qwen Image Edit。",
      action: selectedShotId ? "定位生成按钮" : "打开第一张分镜",
      done: "当前分镜出现首帧",
    },
    video: {
      title: "第五步：批量生成视频",
      body: "确认首帧后，再到“全剧视频队列”提交。点击生成按钮才会真正开始推理，教学不会替你偷偷启动任务。",
      action: "定位视频队列",
      done: "至少一个镜头出现视频片段",
    },
    timeline: {
      title: "第六步：进入时间线",
      body: "视频生成完成后，打开 Timeline 做镜头排序、时长调整和粗剪。Previs 适合先检查镜头节奏。",
      action: "打开 Timeline",
      done: "Timeline 面板已打开",
    },
  };

  if (!ready) return null;

  if (!open) {
    return (
      <button
        type="button"
        onClick={reopen}
        className="fixed bottom-4 right-4 z-[90] flex items-center gap-2 rounded-full border border-studio-accent/40 bg-studio-panel px-3 py-2 text-xs font-medium text-studio-accent shadow-xl hover:bg-studio-accent/10"
        title="重新打开新手引导"
      >
        <GraduationCap className="h-4 w-4" />
        新手引导
      </button>
    );
  }

  if (intro) {
    return (
      <>
        <div className="pointer-events-none fixed inset-0 z-[80] bg-black/65" aria-hidden="true" />
        <aside
          role="dialog"
          aria-label="AI Movie Studio 制作流程教学"
          className="fixed left-1/2 top-1/2 z-[90] w-[min(520px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-studio-accent/50 bg-studio-panel p-5 text-studio-text shadow-2xl"
        >
          <div className="flex items-start gap-3">
            <div className="rounded-xl bg-studio-accent/15 p-2 text-studio-accent">
              <GraduationCap className="h-6 w-6" />
            </div>
            <div className="min-w-0 flex-1">
              <h2 className="text-base font-semibold">从剧本到成片：制作流程教学</h2>
              <p className="mt-1 text-xs leading-5 text-studio-muted">我会根据当前项目状态带你走一遍完整链路。每一步都会指向真实按钮，完成后自动进入下一步。</p>
            </div>
            <button type="button" onClick={close} className="rounded p-1 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" title="跳过教学">
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            {GUIDE_STEPS.map((step, index) => (
              <div key={step} className="flex items-center gap-2 rounded-lg border border-studio-border bg-studio-bg/60 px-3 py-2">
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-studio-accent/15 text-[10px] font-semibold text-studio-accent">{index + 1}</span>
                <span className="text-xs text-studio-text">{stepLabel(step)}</span>
              </div>
            ))}
          </div>
          <div className="mt-5 flex items-center justify-between gap-2">
            <button type="button" onClick={close} className="text-xs text-studio-muted hover:text-studio-text">跳过，以后从右下角重开</button>
            <button
              type="button"
              onClick={() => { setIntro(false); setManualIndex(null); }}
              className="flex items-center gap-1.5 rounded-lg bg-studio-accent px-4 py-2 text-xs font-medium text-white hover:bg-studio-accentHover"
            >
              开始引导
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </aside>
      </>
    );
  }

  const isDone = currentStep === null;
  const detail = currentStep ? details[currentStep] : null;
  const panelStyle = targetRect
    ? {
      top: Math.min(Math.max(targetRect.bottom + 16, 16), Math.max(16, window.innerHeight - 330)),
      left: Math.min(Math.max(targetRect.left, 16), Math.max(16, window.innerWidth - 376)),
    }
    : undefined;

  return (
    <>
      <div className="pointer-events-none fixed inset-0 z-[80]" aria-hidden="true">
        {targetRect ? (
          <div
            className="absolute rounded-xl border-2 border-studio-accent shadow-[0_0_0_9999px_rgba(2,6,23,0.70)] transition-all duration-200"
            style={{
              top: targetRect.top - 8,
              left: targetRect.left - 8,
              width: targetRect.width + 16,
              height: targetRect.height + 16,
            }}
          />
        ) : (
          <div className="absolute inset-0 bg-black/25" />
        )}
      </div>
      <aside
        role="dialog"
        aria-label="AI Movie Studio 新手引导"
        style={panelStyle}
        className={`fixed z-[90] w-[min(360px,calc(100vw-2rem))] rounded-2xl border border-studio-accent/45 bg-studio-panel/95 p-4 text-studio-text shadow-2xl backdrop-blur-md ${panelStyle ? "" : "bottom-4 right-4"}`}
      >
        <div className="flex items-start gap-2">
          <div className="mt-0.5 rounded-lg bg-studio-accent/15 p-1.5 text-studio-accent">
            <GraduationCap className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">制作引导</h2>
              <div className="flex items-center gap-1">
                <button type="button" onClick={restart} className="rounded p-1 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" title="从第一步重播">
                  <RotateCcw className="h-3.5 w-3.5" />
                </button>
                <button type="button" onClick={close} className="rounded p-1 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" title="跳过教学">
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <p className="mt-0.5 text-[10px] text-studio-muted">步骤会随项目状态自动推进；不会替你启动昂贵的生成任务。</p>
          </div>
        </div>

        <div className="mt-3 flex gap-1" aria-label="教学进度">
          {GUIDE_STEPS.map((step, index) => (
            <div key={step} className={`h-1 flex-1 rounded-full ${index < dataIndex ? "bg-studio-success" : index === currentIndex ? "bg-studio-accent" : "bg-studio-border"}`} title={`${index + 1}. ${stepLabel(step)}`} />
          ))}
        </div>

        {isDone ? (
          <div className="mt-4 rounded-xl border border-studio-success/30 bg-studio-success/10 p-3">
            <div className="flex items-center gap-2 text-sm font-medium text-studio-success">
              <CheckCircle2 className="h-4 w-4" />
              制作主流程已完成
            </div>
            <p className="mt-1 text-xs leading-5 text-studio-muted">你已经走完导入、分镜、首帧、视频和时间线。后续可以回看任意步骤，或继续审核和剪辑。</p>
            <button type="button" onClick={() => setManualIndex(0)} className="mt-3 flex items-center gap-1 text-xs text-studio-accent hover:underline">
              <ArrowLeft className="h-3.5 w-3.5" />回看第一步
            </button>
          </div>
        ) : detail && currentStep ? (
          <div className="mt-4 rounded-xl border border-studio-border bg-studio-bg/60 p-3">
            <div className="flex items-center gap-2 text-studio-accent">
              <Lightbulb className="h-4 w-4" />
              <h3 className="text-xs font-semibold">{detail.title}</h3>
            </div>
            <p className="mt-2 text-xs leading-5 text-studio-muted">{detail.body}</p>
            <div className="mt-2 flex items-start gap-1.5 text-[10px] text-studio-muted">
              <CircleHelp className="mt-0.5 h-3 w-3 shrink-0 text-studio-accent" />
              <span>完成条件：{detail.done}</span>
            </div>
            <button
              type="button"
              onClick={runAction}
              className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg bg-studio-accent px-3 py-2 text-xs font-medium text-white hover:bg-studio-accentHover"
            >
              {detail.action}
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : null}

        <div className="mt-3 flex items-center justify-between gap-2 text-[10px] text-studio-muted">
          <button
            type="button"
            onClick={() => setManualIndex(Math.max(0, currentIndex - 1))}
            disabled={currentIndex === 0}
            className="flex items-center gap-1 hover:text-studio-text disabled:cursor-not-allowed disabled:opacity-30"
          >
            <ArrowLeft className="h-3 w-3" />回看上一步
          </button>
          <span>{isDone ? "已完成" : `步骤 ${currentIndex + 1} / ${GUIDE_STEPS.length}`}</span>
          <button
            type="button"
            onClick={() => setManualIndex(Math.min(dataIndex, currentIndex + 1))}
            disabled={isDone || currentIndex >= dataIndex}
            className="flex items-center gap-1 hover:text-studio-text disabled:cursor-not-allowed disabled:opacity-30"
          >
            继续 <ArrowRight className="h-3 w-3" />
          </button>
        </div>
      </aside>
    </>
  );
}
