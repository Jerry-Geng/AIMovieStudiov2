"use client";

import { useMemo, useState } from "react";
import { Check, Loader2, Play, Save, X } from "lucide-react";
import {
  generateShotFrame,
  generateShotVideo,
  type ShotResponse,
} from "@/lib/api";

export type GeneratorGroupKind = "image" | "video";

export type GeneratorGroupItem = {
  id: string;
  shot_id: string;
  shot_name: string;
  prompt: string;
  negative_prompt: string;
  model_id: string;
  width: number;
  height: number;
  seed: number | null;
  reference_image_paths: string[];
  mode?: "t2v" | "i2v" | "r2v" | "ia2v";
  duration_seconds?: number;
  resolution?: "native" | "fast";
  first_frame_path?: string;
};

export type GeneratorGroupConfig = {
  kind: GeneratorGroupKind;
  items: GeneratorGroupItem[];
};

type ItemState = "idle" | "running" | "succeeded" | "failed";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function recipeParams(shot: ShotResponse): Record<string, unknown> {
  return isRecord(shot.generation_recipe) && isRecord(shot.generation_recipe.params)
    ? shot.generation_recipe.params
    : {};
}

function recipeValue(shot: ShotResponse, key: string): unknown {
  return isRecord(shot.generation_recipe) ? shot.generation_recipe[key] : undefined;
}

function shotReferences(shot: ShotResponse): string[] {
  const recipeRefs = recipeValue(shot, "reference_paths");
  if (Array.isArray(recipeRefs)) return recipeRefs.filter((path): path is string => typeof path === "string" && !!path);
  return (shot.assets || []).flatMap((asset) => {
    if (!isRecord(asset)) return [];
    const path = typeof asset.image_path === "string" ? asset.image_path : "";
    return path ? [path] : [];
  });
}

export function buildGeneratorGroup(kind: GeneratorGroupKind, shots: ShotResponse[]): GeneratorGroupConfig {
  return {
    kind,
    items: shots.map((shot) => {
      const params = recipeParams(shot);
      const prompt = typeof recipeValue(shot, "resolved_prompt") === "string"
        ? recipeValue(shot, "resolved_prompt") as string
        : shot.description || "";
      const negative = typeof recipeValue(shot, "resolved_negative_prompt") === "string"
        ? recipeValue(shot, "resolved_negative_prompt") as string
        : "";
      const modelId = typeof recipeValue(shot, "model_id") === "string" && recipeValue(shot, "model_id")
        ? recipeValue(shot, "model_id") as string
        : kind === "image" ? "qwen_image" : "fal_seedance_2_5";
      const firstFrame = shot.frame_image_path || undefined;
      return {
        id: `shot-${shot.id}`,
        shot_id: shot.id,
        shot_name: shot.name,
        prompt,
        negative_prompt: negative,
        model_id: modelId,
        width: Math.round(numberOr(params.width, 1024)),
        height: Math.round(numberOr(params.height, 1024)),
        seed: typeof recipeValue(shot, "seed") === "number" ? recipeValue(shot, "seed") as number : null,
        reference_image_paths: shotReferences(shot),
        mode: kind === "video" ? (firstFrame ? "i2v" : "t2v") : undefined,
        duration_seconds: kind === "video" ? Math.min(30, Math.max(1, Math.round(shot.planned_video_duration_seconds || 5))) : undefined,
        resolution: kind === "video" ? "native" : undefined,
        first_frame_path: firstFrame,
      };
    }),
  };
}

export function parseGeneratorGroup(value: unknown): GeneratorGroupConfig | null {
  if (!isRecord(value) || (value.kind !== "image" && value.kind !== "video") || !Array.isArray(value.items)) return null;
  const items = value.items.filter(isRecord).flatMap((item, index) => {
    if (typeof item.shot_id !== "string" || typeof item.prompt !== "string" || typeof item.model_id !== "string") return [];
    const mode = item.mode === "i2v" || item.mode === "r2v" || item.mode === "ia2v" ? item.mode : "t2v";
    const resolution = item.resolution === "fast" ? "fast" : "native";
    return [{
      id: typeof item.id === "string" ? item.id : `item-${index + 1}`,
      shot_id: item.shot_id,
      shot_name: typeof item.shot_name === "string" ? item.shot_name : item.shot_id,
      prompt: item.prompt,
      negative_prompt: typeof item.negative_prompt === "string" ? item.negative_prompt : "",
      model_id: item.model_id,
      width: Math.round(numberOr(item.width, 1024)),
      height: Math.round(numberOr(item.height, 1024)),
      seed: typeof item.seed === "number" ? item.seed : null,
      reference_image_paths: Array.isArray(item.reference_image_paths)
        ? item.reference_image_paths.filter((path): path is string => typeof path === "string")
        : [],
      mode: value.kind === "video" ? mode as GeneratorGroupItem["mode"] : undefined,
      duration_seconds: value.kind === "video" ? Math.min(30, Math.max(1, numberOr(item.duration_seconds, 5))) : undefined,
      resolution: value.kind === "video" ? resolution as GeneratorGroupItem["resolution"] : undefined,
      first_frame_path: typeof item.first_frame_path === "string" ? item.first_frame_path : undefined,
    }];
  });
  return { kind: value.kind, items };
}

export function GeneratorGroupPanel({
  projectId,
  config,
  onSave,
}: {
  projectId: string;
  config: GeneratorGroupConfig;
  onSave: (config: GeneratorGroupConfig) => void;
}) {
  const [draft, setDraft] = useState(config);
  const [states, setStates] = useState<Record<string, ItemState>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [saved, setSaved] = useState(false);

  const updateItem = (id: string, patch: Partial<GeneratorGroupItem>) => {
    setDraft((current) => ({
      ...current,
      items: current.items.map((item) => item.id === id ? { ...item, ...patch } : item),
    }));
    setSaved(false);
  };

  const submitItem = async (item: GeneratorGroupItem) => {
    if (config.kind === "image") {
      await generateShotFrame(
        item.shot_id,
        item.prompt,
        item.model_id,
        item.negative_prompt,
        item.width,
        item.height,
        item.seed ?? undefined,
        item.reference_image_paths,
      );
      return;
    }
    await generateShotVideo({
      project_id: projectId,
      shot_id: item.shot_id,
      prompt: item.prompt,
      negative_prompt: item.negative_prompt,
      model_id: item.model_id,
      mode: item.mode || "t2v",
      duration_seconds: item.duration_seconds,
      resolution: item.resolution,
      seed: item.seed ?? undefined,
      first_frame_path: item.first_frame_path,
      reference_image_paths: item.reference_image_paths,
    });
  };

  const submitGroup = async () => {
    if (!draft.items.length || submitting) return;
    onSave(draft);
    setSubmitting(true);
    for (const item of draft.items) {
      setStates((current) => ({ ...current, [item.id]: "running" }));
      try {
        await submitItem(item);
        setStates((current) => ({ ...current, [item.id]: "succeeded" }));
        setErrors((current) => { const next = { ...current }; delete next[item.id]; return next; });
      } catch (error) {
        setStates((current) => ({ ...current, [item.id]: "failed" }));
        setErrors((current) => ({ ...current, [item.id]: error instanceof Error ? error.message : "提交失败" }));
      }
    }
    setSubmitting(false);
  };

  const completed = useMemo(() => Object.values(states).filter((state) => state === "succeeded").length, [states]);

  return (
    <div className="mt-3 rounded-lg border border-cyan-400/20 bg-cyan-950/10 p-2">
      <div className="flex items-center gap-2">
        <p className="flex-1 text-[10px] font-semibold text-cyan-200">生成器组 · {draft.items.length} 个镜头</p>
        <span className="text-[9px] text-studio-muted">{completed}/{draft.items.length} 已提交</span>
        <button type="button" className="flex items-center gap-1 rounded border border-cyan-400/30 px-2 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/20"
          onClick={() => { onSave(draft); setSaved(true); }}><Save className="h-3 w-3" />保存组</button>
        <button type="button" disabled={submitting || !draft.items.length} className="flex items-center gap-1 rounded bg-cyan-500/20 px-2 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/30 disabled:opacity-40"
          onClick={() => void submitGroup()}>{submitting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}提交组</button>
      </div>
      {saved && <p className="mt-1 text-[9px] text-emerald-300">生成器组已保存</p>}
      <div className="mt-2 max-h-[430px] space-y-2 overflow-y-auto pr-1">
        {draft.items.map((item, index) => {
          const state = states[item.id] || "idle";
          return (
            <div key={item.id} className="rounded-md border border-studio-border bg-studio-bg/50 p-2">
              <div className="flex items-center gap-2">
                <span className="text-[9px] text-studio-muted">#{index + 1}</span>
                <span className="flex-1 truncate text-[10px] font-medium text-studio-text">{item.shot_name}</span>
                {state === "running" && <Loader2 className="h-3 w-3 animate-spin text-cyan-300" />}
                {state === "succeeded" && <Check className="h-3 w-3 text-emerald-300" />}
                {state === "failed" && <X className="h-3 w-3 text-red-300" />}
              </div>
              <textarea value={item.prompt} rows={2} onChange={(event) => updateItem(item.id, { prompt: event.target.value })}
                className="mt-2 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] leading-4 text-studio-text outline-none focus:border-cyan-400" placeholder="正向提示词" />
              <textarea value={item.negative_prompt} rows={1} onChange={(event) => updateItem(item.id, { negative_prompt: event.target.value })}
                className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] leading-4 text-studio-muted outline-none focus:border-cyan-400" placeholder="反向提示词" />
              <div className="mt-1 grid grid-cols-2 gap-1">
                <input value={item.model_id} onChange={(event) => updateItem(item.id, { model_id: event.target.value })}
                  className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none focus:border-cyan-400" placeholder="模型 ID" />
                <textarea rows={2} value={item.reference_image_paths.join("\n")} onChange={(event) => updateItem(item.id, { reference_image_paths: event.target.value.split("\n").map((path) => path.trim()).filter(Boolean) })}
                  className="resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-muted outline-none focus:border-cyan-400" placeholder="参考路径，逐行" />
              </div>
              {config.kind === "image" ? (
                <div className="mt-1 grid grid-cols-3 gap-1">
                  <input type="number" value={item.width} onChange={(event) => updateItem(item.id, { width: Number(event.target.value) || 1024 })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none" aria-label="宽度" />
                  <input type="number" value={item.height} onChange={(event) => updateItem(item.id, { height: Number(event.target.value) || 1024 })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none" aria-label="高度" />
                  <input type="number" value={item.seed ?? ""} onChange={(event) => updateItem(item.id, { seed: event.target.value ? Number(event.target.value) : null })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none" placeholder="种子" aria-label="种子" />
                </div>
              ) : (
                <div className="mt-1 grid grid-cols-3 gap-1">
                  <select value={item.mode || "t2v"} onChange={(event) => updateItem(item.id, { mode: event.target.value as GeneratorGroupItem["mode"] })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none"><option value="t2v">文生视频</option><option value="i2v">图生视频</option><option value="r2v">参考生视频</option><option value="ia2v">图音生视频</option></select>
                  <input type="number" min={1} max={30} value={item.duration_seconds || 5} onChange={(event) => updateItem(item.id, { duration_seconds: Number(event.target.value) || 5 })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none" aria-label="时长" />
                  <select value={item.resolution || "native"} onChange={(event) => updateItem(item.id, { resolution: event.target.value as GeneratorGroupItem["resolution"] })}
                    className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text outline-none"><option value="native">原生</option><option value="fast">快速预览</option></select>
                </div>
              )}
              {errors[item.id] && <p className="mt-1 text-[9px] text-red-300">{errors[item.id]}</p>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
