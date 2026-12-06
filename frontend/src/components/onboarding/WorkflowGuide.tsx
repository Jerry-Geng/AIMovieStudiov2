"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowRight, CheckCircle2, GraduationCap, Lightbulb, X } from "lucide-react";
import type { SceneResponse, ShotResponse } from "@/lib/api";

type GuideStep = "import" | "drafts" | "frame" | "video" | "done";

interface WorkflowGuideProps {
  projectId: string;
  scenes: SceneResponse[];
  shots: ShotResponse[];
  onOpenImport: () => void;
  onOpenFirstShot: () => void;
  onOpenVideoQueue: () => void;
}

function hasScriptBreakdown(scenes: SceneResponse[]) {
  return scenes.some((scene) => Array.isArray(scene.script_breakdown) && scene.script_breakdown.length > 0);
}

function hasVideo(shot: ShotResponse) {
  const candidate = shot as ShotResponse & { video_takes?: unknown[] };
  return Boolean(shot.video_clip_path) || (Array.isArray(candidate.video_takes) && candidate.video_takes.length > 0);
}

export function WorkflowGuide({
  projectId,
  scenes,
  shots,
  onOpenImport,
  onOpenFirstShot,
  onOpenVideoQueue,
}: WorkflowGuideProps) {
  const storageKey = `ai-movie-studio:workflow-guide:v1:${projectId}`;
  const [open, setOpen] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    try {
      setOpen(window.localStorage.getItem(storageKey) !== "dismissed");
    } catch {
      setOpen(true);
    }
    setReady(true);
  }, [storageKey]);

  const step = useMemo<GuideStep>(() => {
    if (scenes.length === 0) return "import";
    if (hasScriptBreakdown(scenes) && shots.length === 0) return "drafts";
    if (shots.length > 0 && !shots.some((shot) => Boolean(shot.frame_image_path))) return "frame";
    if (shots.some((shot) => Boolean(shot.frame_image_path)) && !shots.some(hasVideo)) return "video";
    return "done";
  }, [scenes, shots]);

  const close = () => {
    setOpen(false);
    try {
      window.localStorage.setItem(storageKey, "dismissed");
    } catch {
      // The guide remains available from the floating button if storage is unavailable.
    }
  };

  const reopen = () => {
    setOpen(true);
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

  if (!ready) return null;

  if (!open) {
    return (
      <button
        type="button"
        onClick={reopen}
        className="fixed bottom-4 right-4 z-[70] flex items-center gap-2 rounded-full border border-studio-accent/40 bg-studio-panel px-3 py-2 text-xs font-medium text-studio-accent shadow-xl hover:bg-studio-accent/10"
        title="重新打开新手引导"
      >
        <GraduationCap className="h-4 w-4" />
        新手引导
      </button>
    );
  }

  const stepContent: Record<Exclude<GuideStep, "done">, { title: string; body: string; action: string; onAction: () => void }> = {
    import: {
      title: "第一步：导入剧本",
      body: "先导入 Fountain 或 Final Draft 剧本。导入只创建场景和剧本镜头，不会立刻生成图片。",
      action: "打开剧本导入",
      onAction: onOpenImport,
    },
    drafts: {
      title: "第二步：创建生产分镜",
      body: "剧本镜头只是计划。点击左侧“Add draft shots from all screenplay scenes”，把它们转换成可绑定素材、可生成图片的草稿分镜。",
      action: "定位并创建草稿分镜",
      onAction: createDraftShots,
    },
    frame: {
      title: "第三步：生成第一张分镜帧",
      body: "先选一张草稿分镜，检查人物和场景参考图，再生成一张帧。含参考图时系统会优先选择支持参考图的模型。",
      action: "打开第一张分镜",
      onAction: onOpenFirstShot,
    },
    video: {
      title: "第四步：生成视频",
      body: "确认分镜帧通过审核后，再进入视频队列。视频会使用已审核的分镜帧，不会替你跳过审核。",
      action: "打开视频队列",
      onAction: onOpenVideoQueue,
    },
  };

  return (
    <aside
      role="dialog"
      aria-label="AI Movie Studio 新手引导"
      className="fixed bottom-4 right-4 z-[70] w-[min(360px,calc(100vw-2rem))] rounded-2xl border border-studio-accent/40 bg-studio-panel/95 p-4 text-studio-text shadow-2xl backdrop-blur-md"
    >
      <div className="flex items-start gap-2">
        <div className="mt-0.5 rounded-lg bg-studio-accent/15 p-1.5 text-studio-accent">
          <GraduationCap className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">制作引导</h2>
            <button type="button" onClick={close} className="rounded p-1 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" title="暂时关闭">
              <X className="h-4 w-4" />
            </button>
          </div>
          <p className="mt-0.5 text-[10px] text-studio-muted">按当前项目状态告诉你下一步，不需要记按钮位置。</p>
        </div>
      </div>

      {step === "done" ? (
        <div className="mt-4 rounded-xl border border-studio-success/30 bg-studio-success/10 p-3">
          <div className="flex items-center gap-2 text-sm font-medium text-studio-success">
            <CheckCircle2 className="h-4 w-4" />
            当前制作链路已完成
          </div>
          <p className="mt-1 text-xs text-studio-muted">后续可以继续审核、重生成或进入时间线剪辑。</p>
        </div>
      ) : (
        <>
          <div className="mt-4 rounded-xl border border-studio-border bg-studio-bg/60 p-3">
            <div className="flex items-center gap-2 text-studio-accent">
              <Lightbulb className="h-4 w-4" />
              <h3 className="text-xs font-semibold">{stepContent[step].title}</h3>
            </div>
            <p className="mt-2 text-xs leading-5 text-studio-muted">{stepContent[step].body}</p>
            <button
              type="button"
              onClick={stepContent[step].onAction}
              className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg bg-studio-accent px-3 py-2 text-xs font-medium text-white hover:bg-studio-accentHover"
            >
              {stepContent[step].action}
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="mt-3 flex items-center justify-between text-[10px] text-studio-muted">
            <span>步骤 {step === "import" ? 1 : step === "drafts" ? 2 : step === "frame" ? 3 : 4} / 4</span>
            <button type="button" onClick={close} className="hover:text-studio-text">跳过引导</button>
          </div>
        </>
      )}
    </aside>
  );
}
