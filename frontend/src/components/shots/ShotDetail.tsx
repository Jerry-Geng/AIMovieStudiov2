"use client";

import { useState, useEffect, useRef } from "react";
import { useStudioStore } from "@/lib/store";
import {
  type ShotResponse, updateShot, generateShotFrame, checkShotFrameStatus,
  saveImageFromUrl, getShotLinkedReferencePaths, setShotAssetPrimaryVersion,
} from "@/lib/api";
import { useStudioLocale } from "@/components/LocaleProvider";
import {
  Plus, Loader2, ImageIcon, Camera,
  Link2, X, Layers, Sparkles,
  ChevronLeft, ChevronRight, ChevronDown, Settings,
} from "lucide-react";
import { AssetPicker } from "../shared/AssetPicker";
import { ShotFrameLinker } from "../shared/ShotFrameLinker";
import { ModelSelector } from "../shared/ModelSelector";
import { LoRASelector, type LoRASelection } from "../shared/LoRASelector";
import { StepsCfgControl } from "../shared/StepsCfgControl";
import { MegapixelsControl } from "../shared/MegapixelsControl";
import { CheckpointOverride } from "../shared/CheckpointOverride";
import { Lightbox } from "../shared/Lightbox";
import { MultiAnglePanel } from "./MultiAnglePanel";
import { ShotVideoGeneratePanel } from "./ShotVideoGeneratePanel";
import { VariationPanel } from "./VariationPanel";
import { TargetedEditPanel } from "./TargetedEditPanel";
import { RetakePanel } from "./RetakePanel";
import { VideoReviewPanel } from "./VideoReviewPanel";
import { VideoEditPanel } from "./VideoEditPanel";
import { FrameCleanupPanel } from "./FrameCleanupPanel";
import { ReferencePackagePanel } from "./ReferencePackagePanel";
import { ReviewCommentsPanel } from "../shared/ReviewCommentsPanel";
import { useGenerationPolling } from "@/lib/useGenerationPolling";

interface Props {
  shot: ShotResponse;
  projectId: string;
  allShots: ShotResponse[];
  onRefresh: () => Promise<void>;
  onClose: () => void;
}

export function ShotDetail({ shot, projectId, allShots, onRefresh, onClose }: Props) {
  const { imageDrivers, selectedStoryboardDriver, selectedVideoDriver, assets } = useStudioStore();
  const zh = useStudioLocale() === "zh-CN";

  const [prompt, setPrompt] = useState(shot.generation_recipe?.params?.prompt_override || (shot.generation_recipe?.params?.user_prompt ?? (shot.description || shot.generation_recipe?.resolved_prompt || "")));
  const [negativePrompt, setNegativePrompt] = useState(shot.generation_recipe?.resolved_negative_prompt || "");
  const [showAssetPicker, setShowAssetPicker] = useState(false);
  const [linkedImagePaths, setLinkedImagePaths] = useState(() => getShotLinkedReferencePaths(shot.generation_recipe));
  const [showImageLinker, setShowImageLinker] = useState(false);
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const poll = useGenerationPolling();
  const submissionRef = useRef(false);
  const panelRef = useRef<HTMLDivElement>(null);
  const [submitting, setSubmitting] = useState(false);
  const [updatingPin, setUpdatingPin] = useState<string | null>(null);
  const [pinError, setPinError] = useState<string | null>(null);
  const busy = submitting || poll.isRunning;

  // LoRA selections
  const [loras, setLoras] = useState<LoRASelection[]>(shot.generation_recipe?.params?.loras ?? []);
  const [checkpointOverride, setCheckpointOverride] = useState(shot.generation_recipe?.params?.checkpoint_override ?? "");
  const [showAdvanced, setShowAdvanced] = useState(false);

  // Steps & CFG overrides
  const [userSteps, setUserSteps] = useState<number | null>(shot.generation_recipe?.params?.steps ?? null);
  const [userCfg, setUserCfg] = useState<number | null>(shot.generation_recipe?.params?.cfg ?? null);
  const [userMegapixels, setUserMegapixels] = useState<number | null>(shot.generation_recipe?.params?.megapixels ?? null);

  // Sync prompt when navigating between shots
  useEffect(() => {
    const params = shot.generation_recipe?.params;
    setPrompt(params?.prompt_override || (params?.user_prompt ?? (shot.description || shot.generation_recipe?.resolved_prompt || "")));
    setNegativePrompt(shot.generation_recipe?.resolved_negative_prompt || "");
    setLinkedImagePaths(getShotLinkedReferencePaths(shot.generation_recipe));
    setPinError(null);
    setLoras(params?.loras ?? []);
    setCheckpointOverride(params?.checkpoint_override ?? "");
    setUserSteps(params?.steps ?? null);
    setUserCfg(params?.cfg ?? null);
    setUserMegapixels(params?.megapixels ?? null);
  }, [shot.id]);

  const availableAssets = assets.filter((a) => a.primary_image);
  const hasReferenceImages = linkedImagePaths.length > 0 || (shot.assets || []).some((asset: any) => Boolean(asset.image_path));
  const selectedImageDriver = imageDrivers.find((driver) => driver.driver_id === selectedStoryboardDriver);
  const selectedSupportsReferences = selectedImageDriver?.supported_features.includes("image_to_image") ?? false;

  // Next/prev navigation
  const currentIndex = allShots.findIndex((s) => s.id === shot.id);
  const prevShot = currentIndex > 0 ? allShots[currentIndex - 1] : null;
  const nextShot = currentIndex < allShots.length - 1 ? allShots[currentIndex + 1] : null;

  const handleBindAsset = async (asset: any) => {
    const existing = shot.assets || [];
    if (existing.some((a: any) => a.asset_id === asset.id)) return;
    const newAssets = [...existing, {
      asset_id: asset.id, asset_name: asset.name,
      image_path: asset.primary_image, role: asset.type,
    }];
    await updateShot(projectId, shot.id, { assets: newAssets });
    setShowAssetPicker(false);
    await onRefresh();
  };

  const handleUnbindAsset = async (assetId: string) => {
    const newAssets = (shot.assets || []).filter((a: any) => a.asset_id !== assetId);
    await updateShot(projectId, shot.id, { assets: newAssets });
    await onRefresh();
  };

  const handleAssetRetentionChange = async (assetId: string, retention: string) => {
    const newAssets = (shot.assets || []).map((a: any) =>
      a.asset_id === assetId ? { ...a, retention } : a
    );
    await updateShot(projectId, shot.id, { assets: newAssets });
    await onRefresh();
  };

  const handleAssetVersionChange = async (assetId: string, version: number | null) => {
    setUpdatingPin(assetId);
    setPinError(null);
    try {
      await setShotAssetPrimaryVersion(projectId, shot.id, assetId, version);
      await onRefresh();
    } catch (error) {
      setPinError(error instanceof Error ? error.message : (zh ? "参考图版本更新失败" : "Could not update the reference version"));
    } finally {
      setUpdatingPin(null);
    }
  };

  const handleGenerateFrame = async () => {
    if (submissionRef.current || busy || (!prompt.trim() && shot.generation_recipe?.params?.horizontal_angle == null)) return;
    if (hasReferenceImages && !selectedSupportsReferences) {
      poll.setError(zh
        ? "当前镜头包含参考图，但所选模型不支持参考图。请改用带 Img2Img 标记的模型（例如 Qwen Image Edit）。"
        : "This shot has reference images, but the selected model does not support them. Choose a model marked Img2Img, such as Qwen Image Edit.");
      return;
    }
    submissionRef.current = true;
    setSubmitting(true);
    const recipeParams = shot.generation_recipe?.params;
    const genWidth = recipeParams?.width ?? 1344;
    const genHeight = recipeParams?.height ?? 768;

    try {
      const extraParams: Record<string, any> = {};
      if (loras.length > 0) {
        extraParams.loras = loras;
      }
      if (checkpointOverride) {
        extraParams.checkpoint_override = checkpointOverride;
      }
      if (userSteps !== null) extraParams.steps = userSteps;
      if (userCfg !== null) extraParams.cfg = userCfg;
      if (userMegapixels !== null) extraParams.megapixels = userMegapixels;
      const resp = await generateShotFrame(
        shot.id, prompt, selectedStoryboardDriver,
        negativePrompt || undefined, genWidth, genHeight, shot.generation_recipe?.seed ?? undefined,
        linkedImagePaths.length > 0 ? linkedImagePaths : undefined,
        shot.generation_recipe?.denoise ?? undefined, undefined, undefined,
        recipeParams?.horizontal_angle, recipeParams?.vertical_angle, recipeParams?.zoom, recipeParams?.composition_preset,
        Object.keys(extraParams).length > 0 ? extraParams : undefined,
        recipeParams?.prompt_override ? prompt : undefined,
      );
      if (resp.status === "failed") { poll.setError(resp.error_message || "Failed"); return; }

      useStudioStore.getState().addActiveFrameJob({
        job_id: resp.job_id, model_id: selectedStoryboardDriver, shot_id: shot.id, on_complete: "update_shot",
      });

      poll.startPolling(
        () => checkShotFrameStatus(resp.job_id, selectedStoryboardDriver),
        async (st) => {
          const remoteFramePath = st.image_urls?.[0] || "";
          // Save the generated image to the vault so it appears in the library
          let framePath = remoteFramePath;
          if (remoteFramePath) {
            try {
              const saved = await saveImageFromUrl(projectId, remoteFramePath);
              framePath = saved.image_url;
            } catch (e) {
              console.error("Failed to save generated image to vault:", e);
            }
          }
          await updateShot(projectId, shot.id, {
            frame_image_path: framePath,
            status: "frame_generated",
          });
          await onRefresh();
        },
        { intervalMs: 3000, jobId: resp.job_id }
      );
    } catch (err) {
      poll.setError(err instanceof Error ? err.message : "Failed");
    } finally {
      submissionRef.current = false;
      setSubmitting(false);
    }
  };

  // Ctrl+Enter to generate — use ref to avoid stale closure
  const generateRef = useRef(handleGenerateFrame);
  generateRef.current = handleGenerateFrame;
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.defaultPrevented || !(e.target instanceof Node) || !panelRef.current?.contains(e.target)) return;
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !busy) {
        e.preventDefault();
        generateRef.current();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [busy]);

  const navigateToShot = (shotId: string) => {
    useStudioStore.getState().setSelectedShotId(shotId);
  };

  return (
    <div ref={panelRef} className="h-full flex flex-col">
      {/* Header bar with nav */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-studio-border shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          {prevShot && (
            <button onClick={() => navigateToShot(prevShot.id)} className="p-1 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors" title="Previous shot">
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
          )}
          <div className="min-w-0">
            <h2 className="text-xs font-semibold truncate">{shot.name}</h2>
            <p className="text-[10px] text-studio-muted truncate">{shot.description || "No description"}</p>
          </div>
          {nextShot && (
            <button onClick={() => navigateToShot(nextShot.id)} className="p-1 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors" title="Next shot">
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
        <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-text transition-colors">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Scrollable content */}
      <div className="flex-1 overflow-auto p-4">
        <div className="max-w-2xl mx-auto space-y-3">
          {/* Frame preview */}
          <div
            className="bg-studio-panel rounded-lg border border-studio-border overflow-hidden flex items-center justify-center relative group cursor-zoom-in"
            style={{ aspectRatio: shot.generation_recipe?.params?.width && shot.generation_recipe?.params?.height
              ? `${shot.generation_recipe.params.width} / ${shot.generation_recipe.params.height}`
              : "16 / 9" }}
            onClick={() => shot.frame_image_path && setLightboxUrl(shot.frame_image_path)}
          >
            {shot.frame_image_path ? (
              <img src={shot.frame_image_path} alt="Frame" className="w-full h-full object-contain" />
            ) : (
              <div className="text-center text-studio-muted">
                <ImageIcon className="w-10 h-10 mx-auto mb-1.5 opacity-50" />
                <p className="text-xs">No frame generated yet</p>
              </div>
            )}
          </div>

          {/* Angle images */}
          {Object.keys(shot.angle_images || {}).length > 0 && (
            <div>
              <h3 className="text-xs font-semibold flex items-center gap-1.5 mb-2">
                <Camera className="w-3.5 h-3.5 text-studio-accent" />
                Camera Angles ({Object.keys(shot.angle_images).length})
              </h3>
              <div className="grid grid-cols-4 gap-1.5">
                {Object.entries(shot.angle_images).map(([angle, url]) => (
                  <div key={angle} className="cursor-zoom-in" onClick={() => setLightboxUrl(url as string)}>
                    <img src={url as string} alt={angle} className="w-full aspect-video object-cover rounded-lg border border-studio-border hover:border-studio-accent/40 transition-colors" />
                    <p className="text-[10px] text-studio-muted mt-0.5 text-center capitalize">{angle.replace(/_/g, " ")}</p>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Reference assets */}
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <h3 className="text-xs font-semibold flex items-center gap-1.5">
                <Layers className="w-3.5 h-3.5 text-studio-accent" />
                Reference Assets
              </h3>
              <button onClick={() => setShowAssetPicker(!showAssetPicker)} className="flex items-center gap-1 px-2 py-0.5 text-[10px] rounded-lg bg-studio-panel hover:bg-studio-panelHover border border-studio-border transition-colors">
                <Plus className="w-2.5 h-2.5" /> Add Asset
              </button>
            </div>

            {showAssetPicker && (
              <div className="mb-2">
                <AssetPicker
                  assets={availableAssets.map((a) => ({ ...a, primary_image: a.primary_image ?? undefined }))}
                  excludeIds={new Set((shot.assets || []).map((a: any) => a.asset_id))}
                  onSelect={handleBindAsset}
                  onClose={() => setShowAssetPicker(false)}
                  compact
                />
              </div>
            )}

            {pinError && <p role="alert" className="mb-1.5 text-xs text-studio-danger">{pinError}</p>}
            <div className="flex gap-1.5 flex-wrap">
              {(shot.assets || []).map((a: any) => {
                const card = assets.find((asset) => asset.id === a.asset_id && asset.project_id === projectId);
                const versions = card?.primary_image_versions ?? [];
                const pin = a.primary_image_pin;
                const sheet = card?.type === "character" && card.use_character_sheet_for_generation
                  ? card.character_sheet_path : null;
                const image = pin?.image_url || sheet || card?.primary_image || a.image_path;
                const activeRefLabel = sheet ? (zh ? "跟随角色设定图" : "Follow character sheet")
                  : (zh ? "跟随素材主图" : "Follow primary image");
                return (
                  <div key={a.asset_id} className="group flex flex-col gap-1 px-2 py-1 bg-studio-panel rounded-lg border border-studio-border text-[10px]">
                    <div className="flex items-center gap-1.5">
                      {image && <img src={image} alt="" className="w-5 h-5 rounded object-cover" />}
                      <span>{a.asset_name}</span>
                      <span className="text-[9px] text-studio-muted capitalize">{a.role ?? a.asset_type}</span>
                      <button onClick={() => handleUnbindAsset(a.asset_id)} className="opacity-0 group-hover:opacity-100 p-0.5 rounded hover:bg-studio-danger/20 text-studio-danger transition-all">
                        <X className="w-2.5 h-2.5" />
                      </button>
                    </div>
                    <select
                      value={a.retention || "fully_preserved"}
                      onChange={(e) => handleAssetRetentionChange(a.asset_id, e.target.value)}
                      className="text-[9px] bg-studio-bg border border-studio-border rounded px-1 py-0.5 focus:outline-none focus:border-studio-accent"
                    >
                      <option value="fully_preserved">Preserve Exactly</option>
                      <option value="partially_preserved">Partial Match</option>
                      <option value="attribute_transfer">Attribute Transfer</option>
                      <option value="weak_reference">Loose Reference</option>
                    </select>
                    {(pin || versions.length > 0) && (
                      <select data-locale-ignore
                        value={pin?.version ?? ""}
                        disabled={updatingPin !== null || busy}
                        aria-label={(zh ? "参考图版本：" : "Reference version: ") + a.asset_name}
                        onChange={(event) => { void handleAssetVersionChange(a.asset_id, event.target.value ? Number(event.target.value) : null); }}
                        className="rounded border border-studio-border bg-studio-bg px-1 py-0.5 text-[9px] disabled:opacity-50"
                      >
                        <option value="">{activeRefLabel}</option>
                        {pin && !versions.some((version) => version.version === pin.version) && (
                          <option value={pin.version}>{zh ? "已锁定" : "Pinned"} v{pin.version}</option>
                        )}
                        {versions.map((version) => (
                          <option key={version.version} value={version.version}>
                            {zh ? "锁定主图" : "Pin primary image"} v{version.version}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                );
              })}
              {(shot.assets || []).length === 0 && <p className="text-[10px] text-studio-muted">No assets bound. Add assets for consistency.</p>}
            </div>
          </div>

          <ReferencePackagePanel
            projectId={projectId}
            shotId={shot.id}
            assets={assets}
            allShots={allShots}
            imageDriverId={selectedStoryboardDriver}
            videoDriverId={selectedVideoDriver}
            onUseImageReferences={(paths) => {
              setLinkedImagePaths(paths);
              setShowImageLinker(false);
            }}
          />

          {/* Generate frame */}
          <div className="p-3 bg-studio-panel rounded-lg border border-studio-border">
            <h3 className="text-xs font-semibold mb-2">Generate Storyboard Frame</h3>
            <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={2} placeholder="Describe the shot composition..."
              className="w-full bg-studio-bg border border-studio-border rounded-lg p-2 text-xs mb-1 focus:border-studio-accent focus:ring-2 focus:ring-studio-accent/20 focus:outline-none resize-none"
              />
            <div className="flex justify-end mb-1.5">
              <span className={`text-[9px] ${prompt.trim().split(/\s+/).filter(Boolean).length >= 350 ? "text-green-400" : prompt.trim().split(/\s+/).filter(Boolean).length > 0 ? "text-yellow-400" : "text-studio-muted"}`}>
                Words: {prompt.trim().split(/\s+/).filter(Boolean).length} / 350-500
              </span>
            </div>
            <input value={negativePrompt} onChange={(e) => setNegativePrompt(e.target.value)} placeholder="Negative prompt (optional)..."
              className="w-full bg-studio-bg border border-studio-border rounded-lg p-1.5 text-[10px] mb-2 focus:border-studio-accent focus:outline-none" />

            <div className="flex items-center gap-2 mb-2">
              <label className="text-[10px] text-studio-muted whitespace-nowrap">Model:</label>
              <div data-guide="frame-model" className="flex-1">
                <ModelSelector
                  drivers={imageDrivers}
                  value={selectedStoryboardDriver}
                  onChange={(v) => useStudioStore.getState().setSelectedStoryboardDriver(v)}
                  filterFn={(driver) => hasReferenceImages
                    ? driver.supported_features.includes("image_to_image")
                    : driver.supported_features.includes("text_to_image")}
                  requirements={{
                    minReferenceImages: hasReferenceImages ? Math.max(1, linkedImagePaths.length) : 0,
                    minWidth: shot.generation_recipe?.params?.width ?? 1344,
                    minHeight: shot.generation_recipe?.params?.height ?? 768,
                    requiresLoras: loras.length > 0,
                  }}
                  compact
                  showBadges
                />
              </div>
            </div>
            {hasReferenceImages && (
              <div data-guide="reference-model-help" role="status" className="mb-2 rounded-lg border border-studio-accent/25 bg-studio-accent/10 px-2.5 py-2 text-[10px] leading-4 text-studio-muted">
                <p className="font-medium text-studio-accent">已检测到参考图</p>
                <p className="mt-0.5">
                  参考图用于保持人物或场景一致性；只能选择带 <span className="font-medium text-studio-text">Img2Img</span> 标记的模型。
                  {selectedSupportsReferences ? "当前模型可以使用这些参考图。" : "当前选择不兼容，模型选择器会优先切换到兼容项。"}
                </p>
              </div>
            )}

            <div className="mb-2">
              <ShotFrameLinker
                shots={allShots}
                excludeId={shot.id}
                linkedPaths={linkedImagePaths}
                onLink={(p) => !linkedImagePaths.includes(p) && setLinkedImagePaths([...linkedImagePaths, p])}
                onUnlink={(i) => setLinkedImagePaths(linkedImagePaths.filter((_, idx) => idx !== i))}
                show={showImageLinker}
                onToggle={() => setShowImageLinker(!showImageLinker)}
              />
            </div>

            {/* Advanced: Steps/CFG + LoRAs */}
            <div className="mb-2">
              <button
                onClick={() => setShowAdvanced(!showAdvanced)}
                className="flex items-center gap-1.5 text-[10px] font-semibold text-studio-muted uppercase tracking-wider hover:text-studio-text transition-colors mb-1"
              >
                <Settings className="w-3 h-3" />
                Advanced
                <ChevronDown className={`w-3 h-3 transition-transform ${showAdvanced ? "rotate-180" : ""}`} />
              </button>
              {showAdvanced && (
                <div className="p-2 bg-studio-bg rounded-lg border border-studio-border/50 space-y-3">
                  <StepsCfgControl
                    steps={userSteps}
                    cfg={userCfg}
                    onStepsChange={setUserSteps}
                    onCfgChange={setUserCfg}
                    compact
                  />
                  <MegapixelsControl
                    megapixels={userMegapixels}
                    onChange={setUserMegapixels}
                    compact
                    disabled={!imageDrivers.find((d) => d.driver_id === selectedStoryboardDriver)?.supports_megapixels}
                  />
                  {imageDrivers.find((d) => d.driver_id === selectedStoryboardDriver)?.supports_loras && (
                    <div>
                      <label className="flex items-center gap-1.5 text-[10px] font-semibold text-studio-muted uppercase tracking-wider mb-1.5">
                        <Layers className="w-3 h-3" />
                        LoRAs
                      </label>
                      <LoRASelector selected={loras} onChange={setLoras} compact />
                    </div>
                  )}
                  <CheckpointOverride
                    value={checkpointOverride}
                    onChange={setCheckpointOverride}
                    compact
                  />
                </div>
              )}
            </div>

            <button
              data-guide="generate-frame"
              onClick={handleGenerateFrame}
              disabled={busy || (!prompt.trim() && shot.generation_recipe?.params?.horizontal_angle == null)}
              className="flex items-center gap-1.5 px-3 py-1.5 bg-studio-accent hover:bg-studio-accentHover disabled:opacity-40 disabled:cursor-not-allowed text-white text-xs font-medium rounded-lg transition-all"
            >
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
              {busy ? (
                <span className="flex items-center gap-1.5">
                  {poll.status}
                  <span className="text-[9px] opacity-70">({poll.elapsedDisplay})</span>
                </span>
              ) : (
                <span className="flex items-center gap-1.5">
                  Generate Frame
                  <kbd className="hidden sm:inline text-[9px] px-1 py-0.5 rounded bg-white/10 border border-white/20">Ctrl+↵</kbd>
                </span>
              )}
            </button>
            {poll.error && <p className="mt-2 text-[10px] text-studio-danger bg-studio-danger/10 p-1.5 rounded">{poll.error}</p>}
          </div>

          {/* Single-shot video generation */}
          {shot.frame_image_path && (
            <ShotVideoGeneratePanel
              shot={shot}
              projectId={projectId}
              prompt={prompt}
              referenceImagePaths={linkedImagePaths}
              onRefresh={onRefresh}
            />
          )}

          {/* Multi-angle generation */}
          {shot.frame_image_path && (
            <MultiAnglePanel shot={shot} projectId={projectId} prompt={prompt} onRefresh={onRefresh} />
          )}

          {/* Shot Variation */}
          {shot.frame_image_path && (
            <VariationPanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          )}

          {/* Targeted subject / region edit */}
          {shot.frame_image_path && (
            <TargetedEditPanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          )}
          {shot.frame_image_path && (
            <FrameCleanupPanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          )}

          {/* Last frame continuity */}
          {shot.last_frame_path && (
            <div className="p-3 bg-studio-panel rounded-lg border border-studio-border">
              <h3 className="text-xs font-semibold flex items-center gap-1.5 mb-2">
                <Link2 className="w-3.5 h-3.5 text-studio-accent" /> Last Frame (Continuity)
              </h3>
              <div className="flex items-center gap-2">
                <img src={shot.last_frame_path} alt="Last frame" className="w-24 aspect-video object-cover rounded-lg border border-studio-border cursor-zoom-in" onClick={() => setLightboxUrl(shot.last_frame_path!)} />
                <p className="text-[10px] text-studio-muted">Auto-passes to the next shot's video generation as the first frame anchor for visual continuity.</p>
              </div>
            </div>
          )}

          {/* Frame review and video retake */}
          <VideoReviewPanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          <ReviewCommentsPanel
            projectId={projectId}
            targetType="shot"
            targetId={shot.id}
            targetLabel={shot.name}
          />
          <VideoEditPanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          {shot.video_clip_path && (
            <RetakePanel shot={shot} projectId={projectId} onRefresh={onRefresh} />
          )}

        </div>
      </div>

      {/* Lightbox */}
      {lightboxUrl && (
        <Lightbox src={lightboxUrl} onClose={() => setLightboxUrl(null)} />
      )}
    </div>
  );
}
