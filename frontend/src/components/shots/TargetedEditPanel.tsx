"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Loader2, Pencil, Sparkles } from "lucide-react";
import { useStudioStore } from "@/lib/store";
import {
  checkShotFrameStatus,
  generateTargetedShotEdit,
  saveImageFromUrl,
  updateShot,
  type ShotResponse,
  type TargetedEditScope,
} from "@/lib/api";
import { useGenerationPolling } from "@/lib/useGenerationPolling";

const scopeLabels: Record<TargetedEditScope, string> = {
  full_frame: "Full frame",
  character: "One character",
  expression: "Character expression",
  wardrobe: "Character wardrobe",
  region: "Selected region",
};

export function TargetedEditPanel({ shot, projectId, onRefresh }: { shot: ShotResponse; projectId: string; onRefresh: () => Promise<void> }) {
  const { selectedStoryboardDriver } = useStudioStore();
  const [show, setShow] = useState(false);
  const [scope, setScope] = useState<TargetedEditScope>("character");
  const [targetAssetId, setTargetAssetId] = useState("");
  const [prompt, setPrompt] = useState("");
  const [region, setRegion] = useState({ x: 0.25, y: 0.25, width: 0.5, height: 0.5 });
  const [submitting, setSubmitting] = useState(false);
  const submissionRef = useRef(false);
  const poll = useGenerationPolling();
  const busy = submitting || poll.isRunning;

  const targetAssets = useMemo(() => (shot.assets || []).filter((item: any) => item?.asset_id), [shot.assets]);
  useEffect(() => {
    const firstCharacter = targetAssets.find((item: any) => item.role === "character" || item.asset_type === "character");
    setTargetAssetId(firstCharacter?.asset_id || targetAssets[0]?.asset_id || "");
    setPrompt("");
    setScope("character");
  }, [shot.id, targetAssets]);

  const selectedTarget = targetAssets.find((item: any) => item.asset_id === targetAssetId);

  const handleGenerate = async () => {
    if (submissionRef.current || busy || !shot.frame_image_path || !prompt.trim()) return;
    if (["character", "expression", "wardrobe"].includes(scope) && !targetAssetId) {
      poll.setError("Select a bound character or asset first.");
      return;
    }
    submissionRef.current = true;
    setSubmitting(true);
    try {
      const response = await generateTargetedShotEdit({
        project_id: projectId,
        shot_id: shot.id,
        prompt: prompt.trim(),
        model_id: selectedStoryboardDriver,
        edit_scope: scope,
        target_asset_id: ["character", "expression", "wardrobe"].includes(scope) ? targetAssetId : undefined,
        target_asset_name: selectedTarget?.asset_name,
        edit_region: scope === "region" ? region : undefined,
        source_frame_path: shot.frame_image_path,
        source_frame_version: Number(shot.generation_recipe?.params?.frame_revision || 1),
      });
      if (response.status === "failed") {
        poll.setError(response.error_message || "Targeted edit failed");
        return;
      }
      useStudioStore.getState().addActiveFrameJob({
        job_id: response.job_id, model_id: selectedStoryboardDriver, shot_id: shot.id, on_complete: "update_shot",
      });
      poll.startPolling(
        () => checkShotFrameStatus(response.job_id, selectedStoryboardDriver),
        async (status) => {
          const remoteFramePath = status.image_urls?.[0] || "";
          let framePath = remoteFramePath;
          if (remoteFramePath) {
            try {
              const saved = await saveImageFromUrl(projectId, remoteFramePath);
              framePath = saved.image_url;
            } catch (error) {
              console.warn("Failed to save targeted edit to vault", error);
            }
          }
          await updateShot(projectId, shot.id, { frame_image_path: framePath, status: "frame_generated" });
          setPrompt("");
          await onRefresh();
        },
        { intervalMs: 3000, jobId: response.job_id },
      );
    } catch (error) {
      poll.setError(error instanceof Error ? error.message : "Targeted edit failed");
    } finally {
      submissionRef.current = false;
      setSubmitting(false);
    }
  };

  return (
    <div
      className="rounded-lg border border-studio-border bg-studio-panel p-3 cursor-pointer touch-manipulation lg:cursor-default"
      onClick={(event) => {
        if (show || window.innerWidth >= 1024) return;
        if ((event.target as HTMLElement).closest("button, a, input, textarea, select")) return;
        setShow(true);
      }}
    >
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold"><Pencil className="h-3.5 w-3.5 text-studio-accent" />Targeted Edit</h3>
        <button type="button" onClick={() => setShow((current) => !current)} className="text-[10px] text-studio-muted hover:text-studio-accent">{show ? "Hide" : "Open"}</button>
      </div>
      {!show && <p className="mt-1 text-[10px] text-studio-muted">Change one character's expression or wardrobe, or edit a normalized region while preserving the rest of the frame.</p>}
      {show && <div className="mt-2 space-y-2">
        <div className="grid grid-cols-2 gap-2"><label className="text-[10px] text-studio-muted">Reference scope<select value={scope} onChange={(event) => setScope(event.target.value as TargetedEditScope)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text">{Object.entries(scopeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><div className="text-[10px] text-studio-muted">Source frame<div className="mt-1 truncate rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text">v{shot.generation_recipe?.params?.frame_revision || 1} · current frame</div></div></div>
        {["character", "expression", "wardrobe"].includes(scope) && <label className="block text-[10px] text-studio-muted">Target asset<select value={targetAssetId} onChange={(event) => setTargetAssetId(event.target.value)} className="mt-1 w-full rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text"><option value="">Select bound asset</option>{targetAssets.map((item: any) => <option key={item.asset_id} value={item.asset_id}>{item.asset_name || item.asset_id} · {item.role || item.asset_type || "asset"}</option>)}</select></label>}
        {scope === "region" && <div><p className="text-[10px] text-studio-muted">Normalized region (x, y, width, height)</p><div className="mt-1 grid grid-cols-4 gap-1">{(Object.keys(region) as (keyof typeof region)[]).map((key) => <input key={key} type="number" min={0} max={1} step={0.01} value={region[key]} onChange={(event) => setRegion((current) => ({ ...current, [key]: Math.max(0, Math.min(1, Number(event.target.value) || 0)) }))} className="rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px] text-studio-text" aria-label={key} />)}</div></div>}
        <textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} rows={2} className="w-full resize-y rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text" placeholder="Describe only the requested change, e.g. change Ada's expression to a restrained smile..." />
        <button type="button" disabled={busy || !prompt.trim()} onClick={() => void handleGenerate()} className="flex items-center gap-1.5 rounded bg-studio-accent/20 px-3 py-1.5 text-[10px] font-medium text-studio-accent hover:bg-studio-accent/30 disabled:opacity-40">{busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}{busy ? (poll.status || "Editing...") : "Generate targeted edit"}</button>
        {poll.error && <p className="rounded bg-studio-danger/10 p-1.5 text-[10px] text-studio-danger">{poll.error}</p>}
      </div>}
    </div>
  );
}
