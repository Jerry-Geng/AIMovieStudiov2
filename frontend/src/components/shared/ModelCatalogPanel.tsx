"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Database,
  Loader2,
  RefreshCw,
} from "lucide-react";
import {
  getModelCatalog,
  supportsModelRequirements,
  type ModelCapabilityRequirements,
  type ModelCatalogEntry,
  type ModelCatalogModality,
} from "@/lib/api";

const MODALITIES: { value: "all" | ModelCatalogModality; label: string }[] = [
  { value: "all", label: "All capabilities" },
  { value: "image", label: "Image" },
  { value: "video", label: "Video" },
  { value: "audio", label: "Audio" },
  { value: "text", label: "Text / Director" },
  { value: "analysis", label: "Analysis" },
  { value: "editing", label: "Editing" },
];

function numberOrUndefined(value: string): number | undefined {
  if (!value.trim()) return undefined;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
}

function limitLabel(value: number | null | undefined, suffix = "") {
  return value == null ? "—" : `${value}${suffix}`;
}

function ModelCard({ model }: { model: ModelCatalogEntry }) {
  const capabilityTags = model.supported_features.slice(0, 5);
  return (
    <div className={`rounded-lg border p-3 ${model.available ? "border-studio-border bg-studio-bg" : "border-yellow-500/20 bg-yellow-500/5"}`}>
      <div className="flex items-start gap-2">
        <Database className="w-3.5 h-3.5 text-studio-accent mt-0.5 shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <div className="text-xs font-medium truncate">{model.display_name}</div>
              <div className="text-[9px] text-studio-muted font-mono truncate">{model.model_id}</div>
            </div>
            <span className={`flex items-center gap-1 text-[9px] shrink-0 ${model.available ? "text-green-400" : "text-yellow-400"}`}>
              {model.available ? <CheckCircle2 className="w-3 h-3" /> : <AlertCircle className="w-3 h-3" />}
              {model.available ? "Available" : "Needs setup"}
            </span>
          </div>
          <div className="flex flex-wrap gap-1 mt-1.5">
            <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">{model.modality}</span>
            <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">{model.category}</span>
            <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">{model.entry_type}</span>
            {model.supports_loras && <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-accent/15 text-studio-accent">LoRA</span>}
            {model.supports_audio_input && <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-accent/15 text-studio-accent">Audio input</span>}
          </div>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1 mt-2 text-[9px] text-studio-muted">
            <span>Resolution: {model.max_width && model.max_height ? `${model.max_width}×${model.max_height}` : "—"}</span>
            <span>Duration: {limitLabel(model.max_duration_seconds, "s")}</span>
            <span>Image refs: {model.max_reference_images}</span>
            <span>Video/audio refs: {model.max_reference_videos}/{model.max_reference_audio}</span>
            <span>Concurrency: {model.concurrency_limit || "—"}</span>
            <span>VRAM estimate: {model.estimated_vram_gb == null ? "provider-side" : `~${model.estimated_vram_gb} GB`}</span>
          </div>
          <p className="mt-1 text-[9px] text-studio-muted/70">
            Consumption: {model.compute_unit || "seconds"}; {model.cost_estimate_available ? `${model.cost_currency || "provider"} pricing enabled` : model.category === "local" ? "local / no provider billing" : "provider pricing not configured"}
          </p>
          {capabilityTags.length > 0 && (
            <div className="mt-2 text-[9px] text-studio-muted/70 truncate" title={model.supported_features.join(", ")}>
              {capabilityTags.join(" · ")}
            </div>
          )}
          {model.description && <p className="mt-2 text-[10px] text-studio-muted leading-relaxed">{model.description}</p>}
          {!model.available && model.availability_reason && (
            <p className="mt-1.5 text-[9px] text-yellow-400/80">{model.availability_reason}</p>
          )}
        </div>
      </div>
    </div>
  );
}

export function ModelCatalogPanel() {
  const [models, setModels] = useState<ModelCatalogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [modality, setModality] = useState<"all" | ModelCatalogModality>("all");
  const [minImages, setMinImages] = useState("");
  const [minWidth, setMinWidth] = useState("");
  const [minHeight, setMinHeight] = useState("");
  const [minDuration, setMinDuration] = useState("");
  const [requiresAudio, setRequiresAudio] = useState(false);
  const [requiresLoras, setRequiresLoras] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await getModelCatalog();
      setModels(response.models);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load model catalog");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const requirements = useMemo<ModelCapabilityRequirements>(() => ({
    minReferenceImages: numberOrUndefined(minImages),
    minWidth: numberOrUndefined(minWidth),
    minHeight: numberOrUndefined(minHeight),
    minDurationSeconds: numberOrUndefined(minDuration),
    requiresAudioInput: requiresAudio,
    requiresLoras,
  }), [minImages, minWidth, minHeight, minDuration, requiresAudio, requiresLoras]);

  const filtered = useMemo(
    () => models.filter((model) => (modality === "all" || model.modality === modality) && supportsModelRequirements(model, requirements)),
    [models, modality, requirements],
  );

  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <p className="text-[11px] text-studio-muted leading-relaxed">
            One capability directory for generation drivers and local production services. Filters are requirements, so a model remains visible only when it can satisfy every selected constraint.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="p-1.5 rounded-lg border border-studio-border text-studio-muted hover:text-studio-text hover:border-studio-accent/50 disabled:opacity-40"
          title="Refresh model catalog"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      <div className="grid grid-cols-2 gap-2">
        <label className="text-[10px] text-studio-muted">
          Modality
          <select value={modality} onChange={(event) => setModality(event.target.value as typeof modality)} className="mt-1 w-full bg-studio-panel border border-studio-border rounded-lg px-2 py-1.5 text-xs text-studio-text focus:border-studio-accent focus:outline-none">
            {MODALITIES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label className="text-[10px] text-studio-muted">
          Min image references
          <input type="number" min="0" value={minImages} onChange={(event) => setMinImages(event.target.value)} placeholder="Any" className="mt-1 w-full bg-studio-panel border border-studio-border rounded-lg px-2 py-1.5 text-xs text-studio-text focus:border-studio-accent focus:outline-none" />
        </label>
        <label className="text-[10px] text-studio-muted">
          Min width
          <input type="number" min="1" value={minWidth} onChange={(event) => setMinWidth(event.target.value)} placeholder="Any" className="mt-1 w-full bg-studio-panel border border-studio-border rounded-lg px-2 py-1.5 text-xs text-studio-text focus:border-studio-accent focus:outline-none" />
        </label>
        <label className="text-[10px] text-studio-muted">
          Min height
          <input type="number" min="1" value={minHeight} onChange={(event) => setMinHeight(event.target.value)} placeholder="Any" className="mt-1 w-full bg-studio-panel border border-studio-border rounded-lg px-2 py-1.5 text-xs text-studio-text focus:border-studio-accent focus:outline-none" />
        </label>
        <label className="text-[10px] text-studio-muted">
          Min duration (s)
          <input type="number" min="0" step="0.5" value={minDuration} onChange={(event) => setMinDuration(event.target.value)} placeholder="Any" className="mt-1 w-full bg-studio-panel border border-studio-border rounded-lg px-2 py-1.5 text-xs text-studio-text focus:border-studio-accent focus:outline-none" />
        </label>
        <div className="flex flex-col justify-end gap-1.5 pb-1">
          <label className="flex items-center gap-2 text-[10px] text-studio-muted cursor-pointer">
            <input type="checkbox" checked={requiresAudio} onChange={(event) => setRequiresAudio(event.target.checked)} className="accent-studio-accent" />
            Requires audio input
          </label>
          <label className="flex items-center gap-2 text-[10px] text-studio-muted cursor-pointer">
            <input type="checkbox" checked={requiresLoras} onChange={(event) => setRequiresLoras(event.target.checked)} className="accent-studio-accent" />
            Requires LoRA
          </label>
        </div>
      </div>

      <div className="flex items-center justify-between text-[10px] text-studio-muted">
        <span>{filtered.length} of {models.length} entries match</span>
        {(minImages || minWidth || minHeight || minDuration || requiresAudio || requiresLoras || modality !== "all") && (
          <button type="button" onClick={() => { setModality("all"); setMinImages(""); setMinWidth(""); setMinHeight(""); setMinDuration(""); setRequiresAudio(false); setRequiresLoras(false); }} className="text-studio-accent hover:underline">
            Clear filters
          </button>
        )}
      </div>

      {error && <p className="text-[10px] text-studio-danger">{error}</p>}
      {loading ? (
        <div className="flex items-center gap-2 text-xs text-studio-muted py-3">
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          Loading model catalog...
        </div>
      ) : filtered.length === 0 ? (
        <p className="text-[10px] text-studio-muted text-center py-3">No catalog entry satisfies these requirements.</p>
      ) : (
        <div className="space-y-2 max-h-[30rem] overflow-y-auto pr-1">
          {filtered.map((model) => <ModelCard key={`${model.modality}:${model.model_id}`} model={model} />)}
        </div>
      )}
    </div>
  );
}
