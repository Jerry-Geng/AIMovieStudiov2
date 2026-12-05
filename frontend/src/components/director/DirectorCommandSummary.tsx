"use client";

import { CheckCircle2, Circle, ClipboardList, MessageSquare, ShieldCheck, TriangleAlert } from "lucide-react";
import type { DirectorSession } from "@/lib/api";

type CommandStepId = "conversation" | "creative" | "screenplay" | "references" | "approval";
type CommandStepStatus = "done" | "review" | "active" | "todo";

interface CommandStep {
  id: CommandStepId;
  label: string;
  detail: string;
  status: CommandStepStatus;
  target: string;
}

interface Props {
  session: DirectorSession | null;
  onSelectStep?: (step: CommandStepId) => void;
}

const STATUS_LABELS: Record<CommandStepStatus, string> = {
  done: "已完成",
  review: "待处理",
  active: "进行中",
  todo: "待开始",
};

const STATUS_STYLES: Record<CommandStepStatus, string> = {
  done: "border-emerald-400/25 bg-emerald-500/10 text-emerald-100",
  review: "border-amber-400/30 bg-amber-500/10 text-amber-100",
  active: "border-cyan-400/30 bg-cyan-500/10 text-cyan-100",
  todo: "border-studio-border bg-studio-bg/50 text-studio-muted",
};

function statusIcon(status: CommandStepStatus) {
  if (status === "done") return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-300" />;
  if (status === "review") return <TriangleAlert className="h-3.5 w-3.5 text-amber-300" />;
  if (status === "active") return <MessageSquare className="h-3.5 w-3.5 text-cyan-300" />;
  return <Circle className="h-3.5 w-3.5 text-studio-muted" />;
}

function buildSteps(session: DirectorSession | null): CommandStep[] {
  if (!session) {
    return [
      { id: "conversation", label: "对话", detail: "等待会话", status: "todo", target: "director-conversation" },
      { id: "creative", label: "创意计划", detail: "等待输入", status: "todo", target: "director-creative-plan" },
      { id: "screenplay", label: "分镜计划", detail: "等待创意", status: "todo", target: "director-screenplay-plan" },
      { id: "references", label: "资产与提示词", detail: "等待分镜", status: "todo", target: "director-screenplay-plan" },
      { id: "approval", label: "审批应用", detail: "无待处理项", status: "todo", target: "director-change-review" },
    ];
  }

  const creativePlan = session.creative_plans.at(-1) || null;
  const screenplayPlan = session.screenplay_plans.at(-1) || null;
  const assetPlan = session.asset_plans.at(-1) || null;
  const promptPlan = session.prompt_plans.at(-1) || null;
  const changeSet = session.change_sets.at(-1) || null;
  const pendingCreative = creativePlan?.blocks.filter((block) => block.status === "proposed").length || 0;
  const pendingCards = session.cards.filter((card) => card.status === "proposed").length;
  const pendingChanges = changeSet?.changes.filter((change) => change.status === "pending").length || 0;
  const appliedChanges = changeSet?.changes.filter((change) => change.status === "applied").length || 0;

  return [
    {
      id: "conversation",
      label: "对话",
      detail: `${session.messages.length} 条消息`,
      status: session.messages.length ? "done" : "active",
      target: "director-conversation",
    },
    {
      id: "creative",
      label: "创意计划",
      detail: !creativePlan ? "等待拆解" : pendingCreative ? `${pendingCreative} 项待确认` : "计划已确认",
      status: !creativePlan ? "todo" : pendingCreative ? "review" : "done",
      target: "director-creative-plan",
    },
    {
      id: "screenplay",
      label: "分镜计划",
      detail: !screenplayPlan ? "等待生成" : screenplayPlan.status === "draft" ? `${screenplayPlan.scenes.length} 个场景待审批` : `${screenplayPlan.applied_shot_ids.length} 个镜头已写入`,
      status: !screenplayPlan ? "todo" : screenplayPlan.status === "draft" ? "review" : "done",
      target: "director-screenplay-plan",
    },
    {
      id: "references",
      label: "资产与提示词",
      detail: assetPlan && promptPlan ? `${assetPlan.items.length} 项资产 · ${promptPlan.entries.length} 个镜头` : assetPlan ? "提示词待编译" : promptPlan ? "资产匹配待提取" : "等待分镜",
      status: assetPlan && promptPlan ? "done" : assetPlan || promptPlan ? "review" : "todo",
      target: "director-screenplay-plan",
    },
    {
      id: "approval",
      label: "审批应用",
      detail: pendingChanges ? `${pendingChanges} 项变更待审批` : pendingCards ? `${pendingCards} 张卡片待审批` : appliedChanges ? `${appliedChanges} 项变更已应用` : "无待处理项",
      status: pendingChanges || pendingCards ? "review" : appliedChanges ? "done" : "active",
      target: pendingChanges ? "director-change-review" : "director-cards",
    },
  ];
}

function nextAction(steps: CommandStep[]) {
  const step = steps.find((item) => item.status === "review") || steps.find((item) => item.status === "todo") || steps[steps.length - 1];
  if (step.status === "review") return `下一步：处理${step.label}`;
  if (step.id === "conversation" && step.status === "active") return "下一步：向导演描述创作目标";
  return `下一步：进入${step.label}`;
}

export function DirectorCommandSummary({ session, onSelectStep }: Props) {
  const steps = buildSteps(session);
  const pendingCount = steps.filter((step) => step.status === "review").length;

  return (
    <section className="shrink-0 border-b border-studio-border bg-studio-panel/45 px-4 py-3" aria-label="导演工作流摘要">
      <div className="flex flex-wrap items-center gap-2">
        <div className="mr-2 flex items-center gap-2">
          <ClipboardList className="h-4 w-4 text-cyan-300" />
          <div>
            <p className="text-[11px] font-semibold text-studio-text">原生导演指挥台</p>
            <p className="text-[9px] text-studio-muted">会话 → 创意 → 分镜 → 资产/提示词 → 审批</p>
          </div>
        </div>
        <div className="ml-auto flex items-center gap-2 text-[9px] text-studio-muted">
          <span className="rounded-full border border-studio-border bg-studio-bg/60 px-2 py-1">{session ? `${session.title} · ${session.context.scope}` : "正在加载会话"}</span>
          <span className={`rounded-full border px-2 py-1 ${pendingCount ? "border-amber-400/30 bg-amber-500/10 text-amber-100" : "border-emerald-400/25 bg-emerald-500/10 text-emerald-100"}`}>
            {pendingCount ? `${pendingCount} 个环节待处理` : "审批边界已守住"}
          </span>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2 xl:grid-cols-5">
        {steps.map((step) => (
          <button
            key={step.id}
            type="button"
            onClick={() => {
              onSelectStep?.(step.id);
              document.getElementById(step.target)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }}
            className={`flex min-w-0 items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors hover:border-cyan-300/50 ${STATUS_STYLES[step.status]}`}
            title={`定位到${step.label}`}
          >
            <span className="mt-0.5 shrink-0">{statusIcon(step.status)}</span>
            <span className="min-w-0">
              <span className="flex items-center gap-1 text-[10px] font-semibold">
                <span className="truncate">{step.label}</span>
                <span className="shrink-0 text-[8px] font-normal opacity-70">{STATUS_LABELS[step.status]}</span>
              </span>
              <span className="mt-0.5 block truncate text-[9px] opacity-75">{step.detail}</span>
            </span>
          </button>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[9px] text-studio-muted">
        <span className="text-cyan-100">{nextAction(steps)}</span>
        <span className="inline-flex items-center gap-1"><ShieldCheck className="h-3 w-3 text-emerald-300" />消息只产出建议；写入项目和生成任务仍需显式操作</span>
      </div>
    </section>
  );
}
