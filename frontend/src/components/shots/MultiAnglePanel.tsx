"use client";

import { useMemo, useRef, useState } from "react";
import {
  type ShotResponse,
  type ReferenceKind,
  type ViewVariant,
  updateShot,
  generateCameraAngles,
  checkAnglesStatus,
  generateImage,
  checkGenerationStatus,
  saveImageFromUrl,
  registerViewVariants,
  fetchReferencePackage,
  saveReferencePackage,
  CAMERA_ANGLE_PRESETS,
} from "@/lib/api";
import { Camera, Loader2, ChevronDown, ChevronRight, Image as ImageIcon, Package, Check } from "lucide-react";
import { useGenerationPolling } from "@/lib/useGenerationPolling";
import { useStudioStore } from "@/lib/store";

interface MultiAnglePanelProps {
  shot: ShotResponse;
  projectId: string;
  prompt: string;
  onRefresh: () => Promise<void>;
}

type ViewMode = "angles" | "panorama";
const VIEW_REFERENCE_KINDS: { value: ReferenceKind; label: string }[] = [
  { value: "character", label: "Character" },
  { value: "location", label: "Location" },
  { value: "prop", label: "Prop" },
  { value: "style", label: "Style" },
];

function uniqueVariants(variants: ViewVariant[]): ViewVariant[] {
  const byId = new Map<string, ViewVariant>();
  for (const variant of variants) byId.set(variant.id, variant);
  return [...byId.values()];
}

export function MultiAnglePanel({ shot, projectId, prompt, onRefresh }: MultiAnglePanelProps) {
  const [show, setShow] = useState(false);
  const [viewMode, setViewMode] = useState<ViewMode>("angles");
  const [selectedAngles, setSelectedAngles] = useState<string[]>([]);
  const [referenceKind, setReferenceKind] = useState<ReferenceKind>("location");
  const [selectedVariantIds, setSelectedVariantIds] = useState<string[]>([]);
  const [lastVariants, setLastVariants] = useState<ViewVariant[]>([]);
  const [packageMessage, setPackageMessage] = useState<string | null>(null);
  const poll = useGenerationPolling();
  const submissionRef = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const busy = submitting || poll.isRunning;

  const variants = useMemo(
    () => uniqueVariants([...(shot.view_variants || []), ...lastVariants]),
    [shot.view_variants, lastVariants],
  );

  const toggleAngle = (angle: string) => {
    setSelectedAngles((current) => current.includes(angle)
      ? current.filter((item) => item !== angle)
      : [...current, angle]);
  };

  const registerResults = async (
    records: Array<{
      kind: "camera_angle" | "panorama";
      label: string;
      path: string;
      source_shot_id: string;
      source_image_path: string;
      model_id: string;
      prompt: string;
      angle?: string;
      projection?: string;
      metadata?: Record<string, any>;
    }>,
  ) => {
    const registered = await registerViewVariants(projectId, shot.id, records);
    const paths = new Set(records.map((record) => record.path));
    const fresh = registered.variants.filter((variant) => paths.has(variant.path));
    setLastVariants(fresh);
    setSelectedVariantIds(fresh.map((variant) => variant.id));
    await onRefresh();
    return fresh;
  };

  const finishPanorama = async (imageUrl: string) => {
    const saved = await saveImageFromUrl(projectId, imageUrl, `panorama_${Date.now()}.png`);
    await registerResults([{
      kind: "panorama",
      label: "Equirectangular panorama",
      path: saved.image_url,
      source_shot_id: shot.id,
      source_image_path: shot.frame_image_path!,
      model_id: "qwen_image_edit",
      prompt: `${prompt.trim()} equirectangular environment panorama, 2:1 projection, seamless horizontal surroundings, preserve the source scene identity`.trim(),
      projection: "equirectangular",
      metadata: { source: "single_frame", projection: "equirectangular" },
    }]);
  };

  const handlePanorama = async () => {
    const boundRefPaths = (shot.assets || []).map((asset: any) => asset.image_path).filter(Boolean);
    const panoramaPrompt = `${prompt.trim()} equirectangular environment panorama, 2:1 projection, seamless horizontal surroundings, preserve the source scene identity`.trim();
    const response = await generateImage(
      panoramaPrompt,
      "qwen_image_edit",
      "distorted panorama, seams, duplicated objects, text, watermark",
      1536,
      768,
      undefined,
      [shot.frame_image_path!, ...boundRefPaths],
      { view_variant_kind: "panorama", projection: "equirectangular" },
    );
    if (response.status === "failed") {
      poll.setError(response.error_message || "Panorama generation failed");
      return;
    }
    if (response.status === "completed" && response.image_urls?.[0]) {
      await finishPanorama(response.image_urls[0]);
      return;
    }
    if (!response.job_id) {
      poll.setError("Panorama generation returned no job id");
      return;
    }
    useStudioStore.getState().addActiveFrameJob({
      job_id: response.job_id,
      model_id: "qwen_image_edit",
      shot_id: shot.id,
      on_complete: "refresh_shots",
    });
    poll.startPolling(
      () => checkGenerationStatus(response.job_id, "qwen_image_edit"),
      async (result) => {
        if (!result.image_urls?.[0]) throw new Error("Panorama job completed without an image");
        await finishPanorama(result.image_urls[0]);
      },
      { intervalMs: 3000, jobId: response.job_id },
    );
  };

  const handleAngles = async () => {
    if (selectedAngles.length === 0 || !shot.frame_image_path) return;
    const boundRefPaths = (shot.assets || []).map((asset: any) => asset.image_path).filter(Boolean);
    const response = await generateCameraAngles(
      shot.frame_image_path,
      selectedAngles,
      1024,
      1024,
      undefined,
      "qwen_multiangle",
      prompt,
      boundRefPaths,
    );
    if (response.status === "failed") {
      poll.setError(response.error_message || "Camera-angle generation failed");
      return;
    }
    if (!response.sub_jobs?.length) {
      poll.setError("No camera-angle jobs were returned");
      return;
    }

    const subJobs = response.sub_jobs;
    const results: Record<string, string> = {};
    const finished = new Set<string>();
    const failures = new Map<string, string>();
    for (const sub of subJobs) {
      if (sub.status === "failed") {
        finished.add(sub.sub_job_id);
        failures.set(sub.sub_job_id, sub.error_message || `${sub.angle} failed`);
      }
    }
    if (finished.size === subJobs.length) {
      poll.setError([...failures.values()].join("; "));
      return;
    }

    useStudioStore.getState().addActiveFrameJob({
      job_id: response.job_id || "multi_angle",
      model_id: "qwen_multiangle",
      shot_id: shot.id,
      on_complete: "refresh_shots",
    });
    poll.startPolling(
      async () => {
        for (const sub of subJobs) {
          if (finished.has(sub.sub_job_id)) continue;
          const status = await checkAnglesStatus(sub.sub_job_id, "qwen_multiangle");
          if (status.status === "completed" || status.status === "failed") {
            finished.add(sub.sub_job_id);
            if (status.status === "completed" && status.image_urls?.[0]) results[sub.angle] = status.image_urls[0];
            else failures.set(sub.sub_job_id, status.error_message || `${sub.angle} produced no image`);
          }
        }
        if (finished.size < subJobs.length) return { status: "processing", image_urls: [] };
        return Object.keys(results).length > 0
          ? { status: "completed", image_urls: [] }
          : { status: "failed", image_urls: [], error_message: [...failures.values()].join("; ") };
      },
      async () => {
        const savedResults: Record<string, string> = {};
        for (const [angle, url] of Object.entries(results)) {
          const saved = await saveImageFromUrl(projectId, url, `view_${angle}_${Date.now()}.png`);
          savedResults[angle] = saved.image_url;
        }
        await updateShot(projectId, shot.id, { angle_images: { ...(shot.angle_images || {}), ...savedResults } });
        await registerResults(Object.entries(savedResults).map(([angle, path]) => ({
          kind: "camera_angle" as const,
          label: angle.replace(/_/g, " "),
          path,
          source_shot_id: shot.id,
          source_image_path: shot.frame_image_path!,
          model_id: "qwen_multiangle",
          prompt,
          angle,
          projection: "perspective",
          metadata: { source: "single_frame", angle_set: selectedAngles },
        })));
        setSelectedAngles([]);
        if (failures.size > 0) poll.setError(`${failures.size} angle(s) failed; successful images were saved. ${[...failures.values()].join("; ")}`);
      },
      { intervalMs: 3000, jobId: response.job_id || "multi_angle" },
    );
  };

  const handleGenerate = async () => {
    if (submissionRef.current || busy || !shot.frame_image_path) return;
    submissionRef.current = true;
    setSubmitting(true);
    poll.setError(null);
    setPackageMessage(null);
    try {
      if (viewMode === "panorama") await handlePanorama();
      else await handleAngles();
    } catch (error) {
      poll.setError(error instanceof Error ? error.message : "View generation failed");
    } finally {
      submissionRef.current = false;
      setSubmitting(false);
    }
  };

  const handleAddToReferencePackage = async () => {
    const selected = variants.filter((variant) => selectedVariantIds.includes(variant.id));
    if (selected.length === 0) {
      setPackageMessage("Select at least one generated view first");
      return;
    }
    try {
      const current = await fetchReferencePackage(projectId, shot.id);
      const existingPaths = new Set(current.entries.map((entry) => entry.path));
      const additions = selected
        .filter((variant) => !existingPaths.has(variant.path))
        .map((variant) => ({
          id: `view-${variant.id}`,
          kind: referenceKind,
          path: variant.path,
          label: `${variant.label} · source ${variant.source_shot_id}`,
          asset_id: variant.asset_id || null,
          media_type: "image" as const,
        }));
      if (additions.length === 0) {
        setPackageMessage("Selected views are already in this reference package");
        return;
      }
      await saveReferencePackage(projectId, shot.id, [...current.entries, ...additions], current.revision);
      setPackageMessage(`${additions.length} view(s) added to the reference package`);
    } catch (error) {
      setPackageMessage(error instanceof Error ? error.message : "Failed to update reference package");
    }
  };

  const toggleVariant = (variantId: string) => {
    setSelectedVariantIds((current) => current.includes(variantId)
      ? current.filter((id) => id !== variantId)
      : [...current, variantId]);
  };

  return (
    <div
      className="p-3 bg-studio-panel rounded-lg border border-studio-border cursor-pointer touch-manipulation lg:cursor-default"
      onClick={(event) => {
        if (show || window.innerWidth >= 1024) return;
        if ((event.target as HTMLElement).closest("button, a, input, textarea, select")) return;
        setShow(true);
      }}
    >
      <div className="flex items-center justify-between mb-2">
        <h3 className="text-xs font-semibold flex items-center gap-1.5">
          <Camera className="w-3.5 h-3.5 text-studio-accent" /> View Expansion
        </h3>
        <div className="flex items-center gap-2">
          {busy && <span className="text-[10px] text-studio-muted/70 tabular-nums">{poll.elapsedDisplay}</span>}
          <button onClick={() => setShow(!show)} className="p-1 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors">
            {show ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {show && (
        <div className="animate-fade-in space-y-2">
          <div className="flex gap-1">
            <button onClick={() => setViewMode("angles")} className={`flex-1 px-2 py-1 text-[10px] rounded-lg border ${viewMode === "angles" ? "border-studio-accent bg-studio-accent/15 text-studio-accent" : "border-studio-border text-studio-muted"}`}>
              <Camera className="w-3 h-3 inline mr-1" /> Multi-angle
            </button>
            <button onClick={() => setViewMode("panorama")} className={`flex-1 px-2 py-1 text-[10px] rounded-lg border ${viewMode === "panorama" ? "border-studio-accent bg-studio-accent/15 text-studio-accent" : "border-studio-border text-studio-muted"}`}>
              <ImageIcon className="w-3 h-3 inline mr-1" /> Panorama
            </button>
          </div>

          {viewMode === "angles" ? (
            <>
              <p className="text-[10px] text-studio-muted mb-1.5">Select views (Qwen Multiangle LoRA):</p>
              <div className="flex flex-wrap gap-1">
                {CAMERA_ANGLE_PRESETS.map((preset) => (
                  <button key={preset.value} onClick={() => toggleAngle(preset.value)} className={`flex items-center gap-1 px-2 py-1 text-[10px] rounded-lg border transition-all ${selectedAngles.includes(preset.value) ? "border-studio-accent bg-studio-accent/15 text-studio-accent" : "border-studio-border hover:border-studio-accent/40 text-studio-muted"}`}>
                    <span>{preset.icon}</span>{preset.label}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <button onClick={() => setSelectedAngles(CAMERA_ANGLE_PRESETS.map((preset) => preset.value))} className="text-[10px] text-studio-muted hover:text-studio-accent">Select All</button>
                <button onClick={() => setSelectedAngles([])} className="text-[10px] text-studio-muted hover:text-studio-accent">Clear</button>
                <button onClick={() => setSelectedAngles(["three_quarter_left", "three_quarter_right", "side_left", "side_right"])} className="text-[10px] text-studio-muted hover:text-studio-accent">Coverage Set</button>
                <button onClick={() => setSelectedAngles(["front", "back", "side_left", "side_right"])} className="text-[10px] text-studio-muted hover:text-studio-accent">360° Set</button>
              </div>
            </>
          ) : (
            <p className="text-[10px] text-studio-muted leading-relaxed">Generate a 2:1 equirectangular panorama plate from this single frame. The result keeps the source shot and projection in its provenance record.</p>
          )}

          <button onClick={() => void handleGenerate()} disabled={busy || (viewMode === "angles" && selectedAngles.length === 0)} className="flex items-center gap-1.5 px-3 py-1.5 bg-studio-accent hover:bg-studio-accentHover disabled:opacity-40 disabled:cursor-not-allowed text-white text-[10px] font-medium rounded-lg transition-all">
            {busy ? <Loader2 className="w-3 h-3 animate-spin" /> : viewMode === "panorama" ? <ImageIcon className="w-3 h-3" /> : <Camera className="w-3 h-3" />}
            {busy ? (poll.status || "Working...") : viewMode === "panorama" ? "Generate Panorama" : `Generate ${selectedAngles.length} Angle${selectedAngles.length !== 1 ? "s" : ""}`}
          </button>
          {poll.error && <p className="text-[10px] text-studio-danger bg-studio-danger/10 p-1.5 rounded">{poll.error}</p>}

          {variants.length > 0 && (
            <div className="pt-2 border-t border-studio-border/60 space-y-1.5">
              <div className="flex items-center gap-1.5">
                <Package className="w-3 h-3 text-studio-accent" />
                <span className="text-[10px] font-semibold">View provenance / reference package</span>
              </div>
              <div className="grid grid-cols-2 gap-1">
                {variants.slice(-12).map((variant) => (
                  <label key={variant.id} className="flex items-center gap-1.5 px-1.5 py-1 rounded bg-studio-bg/60 border border-studio-border text-[9px] text-studio-muted cursor-pointer">
                    <input type="checkbox" checked={selectedVariantIds.includes(variant.id)} onChange={() => toggleVariant(variant.id)} />
                    <span className="truncate" title={`${variant.label} · source ${variant.source_shot_id}`}>
                      {variant.kind === "panorama" ? "Panorama" : variant.label}
                    </span>
                    {variant.projection && <span className="ml-auto text-[8px] opacity-60">{variant.projection}</span>}
                  </label>
                ))}
              </div>
              <div className="flex items-center gap-1.5">
                <select value={referenceKind} onChange={(event) => setReferenceKind(event.target.value as ReferenceKind)} className="flex-1 px-2 py-1 bg-studio-bg border border-studio-border rounded text-[9px] text-studio-text">
                  {VIEW_REFERENCE_KINDS.map((kind) => <option key={kind.value} value={kind.value}>{kind.label} reference</option>)}
                </select>
                <button onClick={() => void handleAddToReferencePackage()} className="flex items-center gap-1 px-2 py-1 text-[9px] rounded bg-studio-accent/15 text-studio-accent border border-studio-accent/30 hover:bg-studio-accent/25">
                  <Check className="w-3 h-3" /> Add selected
                </button>
              </div>
              {packageMessage && <p className="text-[9px] text-studio-muted">{packageMessage}</p>}
            </div>
          )}
        </div>
      )}

      {!show && <p className="text-[10px] text-studio-muted">Generate labeled multi-angle views or a panorama from the current frame.</p>}
    </div>
  );
}
