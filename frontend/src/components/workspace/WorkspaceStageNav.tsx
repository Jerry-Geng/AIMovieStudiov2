"use client";

import {
  Boxes,
  Clapperboard,
  FileText,
  Network,
  PackageCheck,
  Scissors,
  Sparkles,
} from "lucide-react";

export const WORKSPACE_STAGES = [
  { id: "script", label: "剧本", shortLabel: "剧本", icon: FileText },
  { id: "assets", label: "资产", shortLabel: "资产", icon: Boxes },
  { id: "storyboard", label: "分镜", shortLabel: "分镜", icon: Clapperboard },
  { id: "canvas", label: "画布", shortLabel: "画布", icon: Network },
  { id: "generate", label: "生成", shortLabel: "生成", icon: Sparkles },
  { id: "timeline", label: "时间线", shortLabel: "时间线", icon: Scissors },
  { id: "delivery", label: "交付", shortLabel: "交付", icon: PackageCheck },
] as const;

export type WorkspaceStage = (typeof WORKSPACE_STAGES)[number]["id"];

export function normalizeWorkspaceStage(value: string | null | undefined): WorkspaceStage {
  return WORKSPACE_STAGES.some((stage) => stage.id === value)
    ? (value as WorkspaceStage)
    : "storyboard";
}

interface WorkspaceStageNavProps {
  activeStage: WorkspaceStage;
  connected: boolean;
  assetsCount: number;
  scenesCount: number;
  shotsCount: number;
  onSelect: (stage: WorkspaceStage) => void;
}

const countForStage = (
  stage: WorkspaceStage,
  counts: Pick<WorkspaceStageNavProps, "assetsCount" | "scenesCount" | "shotsCount">,
) => {
  if (stage === "assets") return counts.assetsCount;
  if (stage === "storyboard" || stage === "generate") return counts.shotsCount;
  if (stage === "script") return counts.scenesCount;
  return null;
};

export function WorkspaceStageNav({
  activeStage,
  connected,
  assetsCount,
  scenesCount,
  shotsCount,
  onSelect,
}: WorkspaceStageNavProps) {
  const counts = { assetsCount, scenesCount, shotsCount };
  const activeIndex = WORKSPACE_STAGES.findIndex((stage) => stage.id === activeStage);

  return (
    <nav
      aria-label="项目制作阶段"
      className="shrink-0 overflow-hidden border-b border-studio-border bg-studio-panel/70 px-2 py-1.5 backdrop-blur-md sm:px-3 sm:py-2"
    >
      <div className="flex min-w-0 items-center gap-2 lg:hidden">
        <label htmlFor="mobile-workspace-stage" className="sr-only">制作阶段</label>
        <select
          id="mobile-workspace-stage"
          value={activeStage}
          onChange={(event) => onSelect(event.target.value as WorkspaceStage)}
          className="min-h-11 min-w-0 flex-1 rounded-lg border border-studio-border bg-studio-panel px-3 text-xs font-medium text-studio-text"
        >
          {WORKSPACE_STAGES.map((stage) => {
            const count = countForStage(stage.id, counts);
            return <option key={stage.id} value={stage.id}>{stage.label}{count !== null ? ` (${count})` : ""}</option>;
          })}
        </select>
        <span className="shrink-0 rounded-full bg-studio-bg/70 px-2.5 py-1 text-[10px] tabular-nums text-studio-muted">
          {activeIndex + 1}/{WORKSPACE_STAGES.length}
        </span>
      </div>

      <div className="mx-auto hidden min-w-0 max-w-[1800px] items-center gap-2 lg:flex">
        <div className="mr-1 hidden shrink-0 items-center gap-2 pr-2 text-[10px] uppercase tracking-[0.18em] text-studio-muted/60 lg:flex">
          <span className={`h-2 w-2 rounded-full ${connected ? "bg-studio-success animate-pulse" : "bg-studio-danger"}`} />
          <span>制作流程</span>
        </div>
        <div className="flex min-w-max items-center gap-2">
          {WORKSPACE_STAGES.map((stage, index) => {
            const Icon = stage.icon;
            const active = activeStage === stage.id;
            const count = countForStage(stage.id, counts);
            return (
              <div key={stage.id} className="flex shrink-0 items-center gap-2">
                {index > 0 && <span className="hidden text-studio-border sm:inline" aria-hidden="true">›</span>}
                <button
                  type="button"
                  aria-current={active ? "step" : undefined}
                  onClick={() => onSelect(stage.id)}
                  className={`group flex min-h-10 shrink-0 items-center gap-1.5 rounded-lg border px-2 py-1.5 text-[11px] font-medium transition-all touch-manipulation sm:px-3 ${
                    active
                      ? "border-studio-accent/70 bg-studio-accent/15 text-studio-text shadow-[0_0_0_1px_rgba(99,102,241,0.15)]"
                      : "border-transparent text-studio-muted hover:border-studio-border hover:bg-studio-panelHover hover:text-studio-text"
                  }`}
                  title={`进入${stage.label}`}
                >
                  <Icon className={`h-3.5 w-3.5 ${active ? "text-studio-accent" : "text-studio-muted group-hover:text-studio-text"}`} />
                  <span>{stage.label}</span>
                  {count !== null && <span className="rounded-full bg-studio-bg/70 px-1.5 text-[9px] text-studio-muted">{count}</span>}
                </button>
              </div>
            );
          })}
        </div>
      </div>
    </nav>
  );
}
