"use client";

import { useMemo, useState } from "react";
import { Check, Loader2, Play, RotateCcw, Save, X } from "lucide-react";
import {
  checkContinuity,
  generateShotFrame,
  generateShotVideo,
  type ContinuityCheckItemRequest,
  type ContinuityCheckResponse,
  type ShotResponse,
} from "@/lib/api";
import { LoRASelector, type LoRASelection } from "@/components/shared/LoRASelector";

export type GeneratorGroupKind = "image" | "video";
export type GeneratorGroupMode = "t2v" | "i2v" | "r2v" | "ia2v";
export type GeneratorGroupResolution = "native" | "fast";

export type GeneratorGroupDefaults = {
  prompt: string;
  negative_prompt: string;
  model_id: string;
  width: number;
  height: number;
  seed: number | null;
  steps: number | null;
  cfg: number | null;
  loras: LoRASelection[];
  reference_image_paths: string[];
  mode?: GeneratorGroupMode;
  duration_seconds?: number;
  resolution?: GeneratorGroupResolution;
};

export type GeneratorGroupOverrides = Partial<GeneratorGroupDefaults>;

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
  steps: number | null;
  cfg: number | null;
  loras: LoRASelection[];
  reference_image_paths: string[];
  mode?: GeneratorGroupMode;
  duration_seconds?: number;
  resolution?: GeneratorGroupResolution;
  first_frame_path?: string;
  overrides?: GeneratorGroupOverrides;
};

export type GeneratorGroupConfig = {
  kind: GeneratorGroupKind;
  defaults: GeneratorGroupDefaults;
  items: GeneratorGroupItem[];
};

type ItemState = "idle" | "running" | "succeeded" | "failed";
type EditableKey = keyof GeneratorGroupDefaults;

const EDITABLE_KEYS: EditableKey[] = [
  "prompt", "negative_prompt", "model_id", "width", "height", "seed", "steps", "cfg",
  "loras", "reference_image_paths", "mode", "duration_seconds", "resolution",
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function nullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((path): path is string => typeof path === "string" && !!path) : [];
}

function loraArray(value: unknown): LoRASelection[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.name !== "string" || typeof item.strength !== "number") return [];
    return [{ name: item.name, strength: item.strength }];
  });
}

function recipeParams(shot: ShotResponse): Record<string, unknown> {
  return isRecord(shot.generation_recipe) && isRecord(shot.generation_recipe.params)
    ? shot.generation_recipe.params : {};
}

function recipeValue(shot: ShotResponse, key: string): unknown {
  return isRecord(shot.generation_recipe) ? shot.generation_recipe[key] : undefined;
}

function shotReferences(shot: ShotResponse): string[] {
  const recipeRefs = recipeValue(shot, "reference_paths");
  if (Array.isArray(recipeRefs)) return stringArray(recipeRefs);
  return (shot.assets || []).flatMap((asset) => {
    if (!isRecord(asset)) return [];
    const path = typeof asset.image_path === "string" ? asset.image_path : "";
    return path ? [path] : [];
  });
}

function defaultsFromItem(item: GeneratorGroupItem): GeneratorGroupDefaults {
  return {
    prompt: item.prompt, negative_prompt: item.negative_prompt, model_id: item.model_id,
    width: item.width, height: item.height, seed: item.seed, steps: item.steps, cfg: item.cfg,
    loras: item.loras, reference_image_paths: item.reference_image_paths, mode: item.mode,
    duration_seconds: item.duration_seconds, resolution: item.resolution,
  };
}

function sameValue(left: unknown, right: unknown): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

function inferOverrides(item: GeneratorGroupItem, defaults: GeneratorGroupDefaults): GeneratorGroupOverrides {
  const overrides: GeneratorGroupOverrides = {};
  EDITABLE_KEYS.forEach((key) => {
    if (!sameValue(item[key], defaults[key])) overrides[key] = item[key] as never;
  });
  return overrides;
}

function normalizedDefaults(value: unknown, fallback: GeneratorGroupDefaults): GeneratorGroupDefaults {
  const source = isRecord(value) ? value : {};
  const sourceLoras = loraArray(source.loras);
  const sourceRefs = stringArray(source.reference_image_paths);
  return {
    prompt: typeof source.prompt === "string" ? source.prompt : fallback.prompt,
    negative_prompt: typeof source.negative_prompt === "string" ? source.negative_prompt : fallback.negative_prompt,
    model_id: typeof source.model_id === "string" && source.model_id ? source.model_id : fallback.model_id,
    width: Math.round(numberOr(source.width, fallback.width)),
    height: Math.round(numberOr(source.height, fallback.height)),
    seed: source.seed === null ? null : (nullableNumber(source.seed) ?? fallback.seed),
    steps: source.steps === null ? null : (nullableNumber(source.steps) ?? fallback.steps),
    cfg: source.cfg === null ? null : (nullableNumber(source.cfg) ?? fallback.cfg),
    loras: sourceLoras.length ? sourceLoras : fallback.loras,
    reference_image_paths: sourceRefs.length ? sourceRefs : fallback.reference_image_paths,
    mode: source.mode === "i2v" || source.mode === "r2v" || source.mode === "ia2v" || source.mode === "t2v" ? source.mode : fallback.mode,
    duration_seconds: typeof source.duration_seconds === "number" ? source.duration_seconds : fallback.duration_seconds,
    resolution: source.resolution === "fast" || source.resolution === "native" ? source.resolution : fallback.resolution,
  };
}

function normalizedConfig(config: GeneratorGroupConfig): GeneratorGroupConfig {
  const first = config.items[0];
  const fallback: GeneratorGroupDefaults = first ? defaultsFromItem(first) : {
    prompt: "", negative_prompt: "", model_id: config.kind === "image" ? "qwen_image" : "fal_seedance_2_5",
    width: 1024, height: 1024, seed: null, steps: null, cfg: null, loras: [], reference_image_paths: [],
    mode: config.kind === "video" ? "t2v" : undefined, duration_seconds: config.kind === "video" ? 5 : undefined,
    resolution: config.kind === "video" ? "native" : undefined,
  };
  const defaults = normalizedDefaults(config.defaults, fallback);
  return {
    kind: config.kind,
    defaults,
    items: config.items.map((item) => ({
      ...item,
      steps: item.steps ?? null,
      cfg: item.cfg ?? null,
      loras: item.loras || [],
      overrides: item.overrides || inferOverrides(item, defaults),
    })),
  };
}

export function buildGeneratorGroup(kind: GeneratorGroupKind, shots: ShotResponse[]): GeneratorGroupConfig {
  const items = shots.map((shot) => {
    const params = recipeParams(shot);
    const prompt = typeof recipeValue(shot, "resolved_prompt") === "string" ? recipeValue(shot, "resolved_prompt") as string : shot.description || "";
    const negative = typeof recipeValue(shot, "resolved_negative_prompt") === "string" ? recipeValue(shot, "resolved_negative_prompt") as string : "";
    const modelId = typeof recipeValue(shot, "model_id") === "string" && recipeValue(shot, "model_id") ? recipeValue(shot, "model_id") as string : kind === "image" ? "qwen_image" : "fal_seedance_2_5";
    const firstFrame = shot.frame_image_path || undefined;
    return {
      id: `shot-${shot.id}`, shot_id: shot.id, shot_name: shot.name, prompt, negative_prompt: negative,
      model_id: modelId, width: Math.round(numberOr(params.width, 1024)), height: Math.round(numberOr(params.height, 1024)),
      seed: nullableNumber(recipeValue(shot, "seed")), steps: nullableNumber(params.steps), cfg: nullableNumber(params.cfg),
      loras: loraArray(params.loras), reference_image_paths: shotReferences(shot),
      mode: kind === "video" ? (firstFrame ? "i2v" : "t2v") as GeneratorGroupMode : undefined,
      duration_seconds: kind === "video" ? Math.min(30, Math.max(1, Math.round(shot.planned_video_duration_seconds || 5))) : undefined,
      resolution: kind === "video" ? "native" as GeneratorGroupResolution : undefined, first_frame_path: firstFrame,
    };
  });
  const defaults = items[0] ? defaultsFromItem(items[0]) : normalizedConfig({ kind, items, defaults: {} as GeneratorGroupDefaults }).defaults;
  return normalizedConfig({ kind, defaults, items: items.map((item) => ({ ...item, overrides: inferOverrides(item, defaults) })) });
}

export function parseGeneratorGroup(value: unknown): GeneratorGroupConfig | null {
  if (!isRecord(value) || (value.kind !== "image" && value.kind !== "video") || !Array.isArray(value.items)) return null;
  const rawItems = value.items.filter(isRecord).flatMap((item, index) => {
    if (typeof item.shot_id !== "string" || typeof item.prompt !== "string" || typeof item.model_id !== "string") return [];
    const mode = item.mode === "i2v" || item.mode === "r2v" || item.mode === "ia2v" ? item.mode : "t2v";
    const resolution = item.resolution === "fast" ? "fast" : "native";
    return [{
      id: typeof item.id === "string" ? item.id : `item-${index + 1}`, shot_id: item.shot_id,
      shot_name: typeof item.shot_name === "string" ? item.shot_name : item.shot_id, prompt: item.prompt,
      negative_prompt: typeof item.negative_prompt === "string" ? item.negative_prompt : "", model_id: item.model_id,
      width: Math.round(numberOr(item.width, 1024)), height: Math.round(numberOr(item.height, 1024)), seed: nullableNumber(item.seed),
      steps: nullableNumber(item.steps), cfg: nullableNumber(item.cfg), loras: loraArray(item.loras),
      reference_image_paths: stringArray(item.reference_image_paths), mode: value.kind === "video" ? mode as GeneratorGroupMode : undefined,
      duration_seconds: value.kind === "video" ? Math.min(30, Math.max(1, numberOr(item.duration_seconds, 5))) : undefined,
      resolution: value.kind === "video" ? resolution as GeneratorGroupResolution : undefined,
      first_frame_path: typeof item.first_frame_path === "string" ? item.first_frame_path : undefined,
      overrides: isRecord(item.overrides) ? item.overrides as GeneratorGroupOverrides : undefined,
    }];
  });
  const fallback: GeneratorGroupDefaults = rawItems[0] ? defaultsFromItem(rawItems[0]) : {
    prompt: "", negative_prompt: "", model_id: value.kind === "image" ? "qwen_image" : "fal_seedance_2_5",
    width: 1024, height: 1024, seed: null, steps: null, cfg: null, loras: [], reference_image_paths: [],
    mode: value.kind === "video" ? "t2v" : undefined, duration_seconds: value.kind === "video" ? 5 : undefined,
    resolution: value.kind === "video" ? "native" : undefined,
  };
  const defaults = normalizedDefaults(value.defaults, fallback);
  return normalizedConfig({ kind: value.kind, defaults, items: rawItems.map((item) => ({ ...item, overrides: item.overrides || inferOverrides(item, defaults) })) });
}

export function GeneratorGroupPanel({ projectId, config, onSave }: { projectId: string; config: GeneratorGroupConfig; onSave: (config: GeneratorGroupConfig) => void }) {
  const [draft, setDraft] = useState(() => normalizedConfig(config));
  const [states, setStates] = useState<Record<string, ItemState>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [saved, setSaved] = useState(false);
  const [checking, setChecking] = useState(false);
  const [promptConfirmed, setPromptConfirmed] = useState(false);
  const [continuity, setContinuity] = useState<ContinuityCheckResponse | null>(null);
  const [checkError, setCheckError] = useState("");

  const updateDefault = <K extends EditableKey>(key: K, value: GeneratorGroupDefaults[K]) => {
    setDraft((current) => ({
      ...current, defaults: { ...current.defaults, [key]: value },
      items: current.items.map((item) => Object.prototype.hasOwnProperty.call(item.overrides || {}, key) ? item : { ...item, [key]: value }),
    }));
    setContinuity(null);
    setCheckError("");
    if (key === "prompt" || key === "negative_prompt") setPromptConfirmed(false);
    setSaved(false);
  };

  const updateItem = (id: string, patch: Partial<GeneratorGroupItem>) => {
    setDraft((current) => ({
      ...current,
      items: current.items.map((item) => {
        if (item.id !== id) return item;
        const overrides = { ...(item.overrides || {}) } as Record<string, unknown>;
        Object.keys(patch).forEach((key) => { if ((EDITABLE_KEYS as string[]).includes(key)) overrides[key] = patch[key as EditableKey]; });
        return { ...item, ...patch, overrides };
      }),
    }));
    setContinuity(null);
    setCheckError("");
    if (Object.prototype.hasOwnProperty.call(patch, "prompt") || Object.prototype.hasOwnProperty.call(patch, "negative_prompt")) {
      setPromptConfirmed(false);
    }
    setSaved(false);
  };

  const resetItem = (id: string) => {
    setDraft((current) => ({ ...current, items: current.items.map((item) => item.id !== id ? item : {
      ...item, ...Object.fromEntries(EDITABLE_KEYS.map((key) => [key, current.defaults[key]])), overrides: {},
    }) }));
    setContinuity(null);
    setCheckError("");
    setPromptConfirmed(false);
    setSaved(false);
  };

  const continuityItems = (): ContinuityCheckItemRequest[] => draft.items.map((item) => ({
    shot_id: item.shot_id,
    model_id: item.model_id,
    prompt: item.prompt,
    prompt_confirmed: promptConfirmed,
    width: item.width,
    height: item.height,
    duration_seconds: item.duration_seconds,
    resolution: item.resolution,
    loras: item.loras,
    reference_image_paths: item.reference_image_paths,
    mode: item.mode || "t2v",
    first_frame_path: item.first_frame_path,
  }));

  const runContinuityCheck = async (): Promise<boolean> => {
    if (!draft.items.length || checking || submitting) return false;
    setChecking(true);
    setCheckError("");
    try {
      const result = await checkContinuity(projectId, draft.kind, continuityItems());
      setContinuity(result);
      return result.valid;
    } catch (error) {
      setContinuity(null);
      setCheckError(error instanceof Error ? error.message : "连续性检查失败");
      return false;
    } finally {
      setChecking(false);
    }
  };

  const submitItem = async (item: GeneratorGroupItem) => {
    const extraParams: Record<string, unknown> = { width: item.width, height: item.height, cfg: item.cfg, steps: item.steps, loras: item.loras };
    if (draft.kind === "image") {
      await generateShotFrame(item.shot_id, item.prompt, item.model_id, item.negative_prompt, item.width, item.height, item.seed ?? undefined, item.reference_image_paths, undefined, item.cfg ?? undefined, item.steps ?? undefined, undefined, undefined, undefined, undefined, extraParams);
      return;
    }
    await generateShotVideo({ project_id: projectId, shot_id: item.shot_id, prompt: item.prompt, negative_prompt: item.negative_prompt, model_id: item.model_id, mode: item.mode || "t2v", duration_seconds: item.duration_seconds, resolution: item.resolution, seed: item.seed ?? undefined, first_frame_path: item.first_frame_path, reference_image_paths: item.reference_image_paths, extra_params: extraParams });
  };

  const submitGroup = async () => {
    if (!draft.items.length || submitting || checking) return;
    const valid = await runContinuityCheck();
    if (!valid) return;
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
  const defaults = draft.defaults;

  return (
    <div className="mt-3 rounded-lg border border-cyan-400/20 bg-cyan-950/10 p-2">
      <div className="flex items-center gap-2">
        <p className="flex-1 text-[10px] font-semibold text-cyan-200">生成器组 · {draft.items.length} 个镜头</p>
        <span className="text-[9px] text-studio-muted">{completed}/{draft.items.length} 已提交</span>
        <button type="button" className="flex items-center gap-1 rounded border border-cyan-400/30 px-2 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/20" onClick={() => { onSave(draft); setSaved(true); }}><Save className="h-3 w-3" />保存组</button>
        <button type="button" disabled={checking || submitting || !draft.items.length} className="flex items-center gap-1 rounded border border-amber-400/30 px-2 py-1 text-[9px] text-amber-100 hover:bg-amber-500/20 disabled:opacity-40" onClick={() => void runContinuityCheck()}>{checking ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}检查连续性</button>
        <button type="button" disabled={checking || submitting || !draft.items.length} className="flex items-center gap-1 rounded bg-cyan-500/20 px-2 py-1 text-[9px] text-cyan-100 hover:bg-cyan-500/30 disabled:opacity-40" onClick={() => void submitGroup()}>{submitting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}提交组</button>
      </div>
      {saved && <p className="mt-1 text-[9px] text-emerald-300">生成器组已保存：默认值与单镜头覆写均已写入配置</p>}
      <label className="mt-2 flex items-center gap-1.5 text-[9px] text-studio-muted">
        <input type="checkbox" checked={promptConfirmed} onChange={(event) => { setPromptConfirmed(event.target.checked); setContinuity(null); }} />
        我已逐镜头确认当前正向提示词
      </label>
      {checkError && <p className="mt-1 text-[9px] text-red-300">连续性检查失败：{checkError}</p>}
      {continuity && <div className={`mt-1 rounded border p-2 text-[9px] ${continuity.valid ? "border-emerald-400/30 bg-emerald-950/20 text-emerald-200" : "border-red-400/30 bg-red-950/20 text-red-200"}`}>
        <p>{continuity.valid ? "连续性检查通过，可以提交生成。" : `连续性检查未通过：${continuity.summary.errors} 个错误，${continuity.summary.warnings} 个警告。`}</p>
        {!continuity.valid && <div className="mt-1 space-y-0.5">{continuity.issues.filter((issue) => issue.severity === "error").slice(0, 6).map((issue, index) => <p key={`${issue.code}-${issue.shot_id}-${index}`}>· {issue.shot_name}：{issue.message}</p>)}</div>}
      </div>}

      <div className="mt-2 rounded-md border border-cyan-400/20 bg-studio-bg/50 p-2">
        <p className="text-[9px] font-semibold text-cyan-100">批量默认参数</p>
        <p className="mt-0.5 text-[9px] text-studio-muted">没有单镜头覆写的项目会跟随这里；单镜头修改后可用“恢复默认”。</p>
        <div className="mt-1 grid grid-cols-2 gap-1"><input value={defaults.model_id} onChange={(event) => updateDefault("model_id", event.target.value)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="默认模型 ID" /><input value={defaults.prompt} onChange={(event) => updateDefault("prompt", event.target.value)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="默认正向提示词" /></div>
        <div className="mt-1 grid grid-cols-3 gap-1"><input type="number" value={defaults.width} onChange={(event) => updateDefault("width", Number(event.target.value) || 1024)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" aria-label="默认宽度" /><input type="number" value={defaults.height} onChange={(event) => updateDefault("height", Number(event.target.value) || 1024)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" aria-label="默认高度" /><input type="number" value={defaults.seed ?? ""} onChange={(event) => updateDefault("seed", event.target.value ? Number(event.target.value) : null)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="默认种子" aria-label="默认种子" /></div>
        <div className="mt-1 grid grid-cols-2 gap-1"><input type="number" value={defaults.steps ?? ""} onChange={(event) => updateDefault("steps", event.target.value ? Number(event.target.value) : null)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="默认步数" aria-label="默认步数" /><input type="number" value={defaults.cfg ?? ""} onChange={(event) => updateDefault("cfg", event.target.value ? Number(event.target.value) : null)} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="默认 CFG" aria-label="默认 CFG" /></div>
        <textarea rows={2} value={defaults.reference_image_paths.join("\n")} onChange={(event) => updateDefault("reference_image_paths", event.target.value.split("\n").map((path) => path.trim()).filter(Boolean))} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-muted" placeholder="默认参考图路径，逐行" />
        <LoRASelector selected={defaults.loras} onChange={(loras) => updateDefault("loras", loras)} compact />
      </div>

      <div className="mt-2 max-h-[520px] space-y-2 overflow-y-auto pr-1">
        {draft.items.map((item, index) => {
          const state = states[item.id] || "idle";
          const overrideCount = Object.keys(item.overrides || {}).length;
          return (
            <div key={item.id} className="rounded-md border border-studio-border bg-studio-bg/50 p-2">
              <div className="flex items-center gap-2"><span className="text-[9px] text-studio-muted">#{index + 1}</span><span className="flex-1 truncate text-[10px] font-medium text-studio-text">{item.shot_name}</span>{overrideCount > 0 && <span className="text-[9px] text-amber-300">{overrideCount} 项覆写</span>}<button type="button" onClick={() => resetItem(item.id)} className="flex items-center gap-1 rounded border border-studio-border px-1.5 py-0.5 text-[9px] text-studio-muted hover:text-studio-text" title="恢复本行默认值"><RotateCcw className="h-3 w-3" />默认</button>{state === "running" && <Loader2 className="h-3 w-3 animate-spin text-cyan-300" />}{state === "succeeded" && <Check className="h-3 w-3 text-emerald-300" />}{state === "failed" && <X className="h-3 w-3 text-red-300" />}</div>
              <textarea value={item.prompt} rows={2} onChange={(event) => updateItem(item.id, { prompt: event.target.value })} className="mt-2 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] leading-4 text-studio-text outline-none focus:border-cyan-400" placeholder="单镜头正向提示词覆写" />
              <textarea value={item.negative_prompt} rows={1} onChange={(event) => updateItem(item.id, { negative_prompt: event.target.value })} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] leading-4 text-studio-muted outline-none focus:border-cyan-400" placeholder="反向提示词覆写" />
              <div className="mt-1 grid grid-cols-2 gap-1"><input value={item.model_id} onChange={(event) => updateItem(item.id, { model_id: event.target.value })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-text" placeholder="模型 ID 覆写" /><textarea rows={2} value={item.reference_image_paths.join("\n")} onChange={(event) => updateItem(item.id, { reference_image_paths: event.target.value.split("\n").map((path) => path.trim()).filter(Boolean) })} className="resize-y rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px] text-studio-muted" placeholder="参考路径覆写，逐行" /></div>
              <div className="mt-1 grid grid-cols-3 gap-1"><input type="number" value={item.width} onChange={(event) => updateItem(item.id, { width: Number(event.target.value) || 1024 })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" aria-label="镜头宽度" /><input type="number" value={item.height} onChange={(event) => updateItem(item.id, { height: Number(event.target.value) || 1024 })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" aria-label="镜头高度" /><input type="number" value={item.seed ?? ""} onChange={(event) => updateItem(item.id, { seed: event.target.value ? Number(event.target.value) : null })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="种子覆写" aria-label="镜头种子" /></div>
              <div className="mt-1 grid grid-cols-2 gap-1"><input type="number" value={item.steps ?? ""} onChange={(event) => updateItem(item.id, { steps: event.target.value ? Number(event.target.value) : null })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="步数覆写" aria-label="镜头步数" /><input type="number" value={item.cfg ?? ""} onChange={(event) => updateItem(item.id, { cfg: event.target.value ? Number(event.target.value) : null })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" placeholder="CFG 覆写" aria-label="镜头 CFG" /></div>
              {draft.kind === "video" && <div className="mt-1 grid grid-cols-3 gap-1"><select value={item.mode || "t2v"} onChange={(event) => updateItem(item.id, { mode: event.target.value as GeneratorGroupMode })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]"><option value="t2v">文生视频</option><option value="i2v">图生视频</option><option value="r2v">参考生视频</option><option value="ia2v">图音生视频</option></select><input type="number" min={1} max={30} value={item.duration_seconds || 5} onChange={(event) => updateItem(item.id, { duration_seconds: Number(event.target.value) || 5 })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]" aria-label="时长" /><select value={item.resolution || "native"} onChange={(event) => updateItem(item.id, { resolution: event.target.value as GeneratorGroupResolution })} className="rounded border border-studio-border bg-studio-panel px-2 py-1 text-[10px]"><option value="native">原生</option><option value="fast">快速预览</option></select></div>}
              <div className="mt-1"><LoRASelector selected={item.loras} onChange={(loras) => updateItem(item.id, { loras })} compact /></div>
              {errors[item.id] && <p className="mt-1 text-[9px] text-red-300">{errors[item.id]}</p>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
