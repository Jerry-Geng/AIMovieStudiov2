"use client";

import { useState, useEffect, useCallback } from "react";
import { useStudioStore } from "@/lib/store";
import {
  indexScreenplayCharacters,
  normalizeScreenplayAssetName,
  suggestScreenplayCharacterIds,
} from "@/lib/screenplayAssetRefs";
import {
  fetchAssets, fetchScenes, createScene, updateScene, deleteScene, deleteAllScenes,
  addSceneReferenceAsset, removeSceneReferenceAsset,
  updateSceneReferenceRetention, syncSceneRecipeToShots, updateSceneScriptBreakdown,
  fetchShots, createShot, syncShotScreenplayAssets,
  type AssetResponse, type SceneResponse, type SceneScriptBreakdownShot, type ShotAssetRef, type ShotResponse,
} from "@/lib/api";
import { Plus, Trash2, Film, Sun, Moon, Sunrise, Sunset, Building2, X, Layers, PanelLeftClose, PanelLeftOpen, Clapperboard, Copy, Check, Maximize2, RefreshCw, Loader2 } from "lucide-react";

const TIME_OF_DAY_ICONS: Record<string, any> = {
  dawn: Sunrise,
  morning: Sun,
  day: Sun,
  golden_hour: Sunset,
  dusk: Sunset,
  night: Moon,
  interior: Building2,
};

const MOODS = ["neutral", "tense", "joyful", "melancholic", "mysterious", "action", "romantic", "horror"];
const TIMES = ["dawn", "morning", "day", "golden_hour", "dusk", "night", "interior"];
const LIGHTINGS = [
  { value: "natural", label: "Natural" },
  { value: "low_key", label: "Low-Key" },
  { value: "high_key", label: "High-Key" },
  { value: "rembrandt", label: "Rembrandt" },
  { value: "split", label: "Split" },
  { value: "backlit", label: "Backlit" },
  { value: "practical", label: "Practical" },
  { value: "chiaroscuro", label: "Chiaroscuro" },
  { value: "golden_hour", label: "Golden Hour" },
  { value: "blue_hour", label: "Blue Hour" },
  { value: "neon", label: "Neon" },
  { value: "moonlight", label: "Moonlight" },
];

const SCREENPLAY_SHOT_TYPES = [
  { value: "establishing", label: "Establishing shot" },
  { value: "wide", label: "Wide shot" },
  { value: "medium", label: "Medium shot" },
  { value: "close_up", label: "Close-up" },
  { value: "extreme_close_up", label: "Extreme close-up" },
  { value: "over_the_shoulder", label: "Over the shoulder" },
  { value: "subsequent", label: "Subsequent shot" },
  { value: "insert", label: "Insert shot" },
  { value: "pov", label: "Point of view" },
  { value: "aerial", label: "Aerial shot" },
  { value: "two_shot", label: "Two shot" },
];

const SCREENPLAY_CAMERA_MOVEMENTS = [
  { value: "static", label: "Static" },
  { value: "dolly_in", label: "Dolly in" },
  { value: "dolly_out", label: "Dolly out" },
  { value: "pan_left", label: "Pan left" },
  { value: "pan_right", label: "Pan right" },
  { value: "tilt_up", label: "Tilt up" },
  { value: "tilt_down", label: "Tilt down" },
  { value: "crane_up", label: "Crane up" },
  { value: "crane_down", label: "Crane down" },
  { value: "orbit_left", label: "Orbit left" },
  { value: "orbit_right", label: "Orbit right" },
  { value: "handheld", label: "Handheld" },
  { value: "zoom_in", label: "Zoom in" },
  { value: "zoom_out", label: "Zoom out" },
  { value: "dolly_zoom", label: "Dolly zoom" },
  { value: "truck_left", label: "Truck left" },
  { value: "truck_right", label: "Truck right" },
  { value: "pedestal_up", label: "Pedestal up" },
  { value: "pedestal_down", label: "Pedestal down" },
  { value: "arc_left", label: "Arc left" },
  { value: "arc_right", label: "Arc right" },
  { value: "shake", label: "Shake" },
  { value: "roll", label: "Roll" },
];

const screenplayCameraMovementLabel = (preset: string) =>
  SCREENPLAY_CAMERA_MOVEMENTS.find((movement) => movement.value === preset)?.label ?? preset.replace(/_/g, " ");

export function ScenePanel({ projectId, planRequest, onPlanRequestHandled }: {
  projectId: string;
  planRequest: { sceneId: string; index: number } | null;
  onPlanRequestHandled: () => void;
}) {
  const {
    scenes, setScenes, selectedSceneId, setSelectedSceneId, setShots,
    assets, selectedAssetId,
  } = useStudioStore();
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [dragOverRecipe, setDragOverRecipe] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState<string | null>(null);
  const [deleteArmed, setDeleteArmed] = useState(false);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkDeleteArmed, setBulkDeleteArmed] = useState(false);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [copiedShotKey, setCopiedShotKey] = useState<string | null>(null);
  const [enlargedBreakdown, setEnlargedBreakdown] = useState<string | null>(null);
  const [focusedPlanIndex, setFocusedPlanIndex] = useState<number | null>(null);
  const [editingBreakdownSceneId, setEditingBreakdownSceneId] = useState<string | null>(null);
  const [breakdownDraft, setBreakdownDraft] = useState<SceneScriptBreakdownShot[]>([]);
  const [screenplayCharacterAssets, setScreenplayCharacterAssets] = useState<AssetResponse[]>([]);
  const [screenplayPropAssets, setScreenplayPropAssets] = useState<AssetResponse[]>([]);
  const [loadingBreakdownAssets, setLoadingBreakdownAssets] = useState(false);
  const [savingBreakdown, setSavingBreakdown] = useState(false);
  const [breakdownError, setBreakdownError] = useState<string | null>(null);
  const [breakdownSaveResult, setBreakdownSaveResult] = useState<{ sceneId: string; shotsSynced: number; overridesPreserved: number } | null>(null);
  const [creatingDraftShotsSceneId, setCreatingDraftShotsSceneId] = useState<string | null>(null);
  const [draftShotsProgress, setDraftShotsProgress] = useState("");
  const [addingRecipeAssetId, setAddingRecipeAssetId] = useState<string | null>(null);

  const refresh = async () => {
    const data = await fetchScenes(projectId);
    setScenes(data);
  };

  const refreshSceneAndShots = async () => {
    const [sceneData, shotData] = await Promise.all([fetchScenes(projectId), fetchShots(projectId)]);
    setScenes(sceneData);
    setShots(shotData);
  };

  useEffect(() => { refresh(); }, [projectId]);

  useEffect(() => {
    if (!planRequest) return;
    setEditingBreakdownSceneId(null);
    setFocusedPlanIndex(planRequest.index);
    setEnlargedBreakdown(planRequest.sceneId);
    onPlanRequestHandled();
  }, [planRequest, onPlanRequestHandled]);

  const focusPlanEntry = useCallback((entry: HTMLDivElement | null) => {
    entry?.scrollIntoView({ block: "nearest" });
    entry?.focus({ preventScroll: true });
  }, []);

  // Close enlarged breakdown overlay on Escape
  useEffect(() => {
    if (!enlargedBreakdown) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !savingBreakdown) {
        setEnlargedBreakdown(null);
        setFocusedPlanIndex(null);
        setEditingBreakdownSceneId(null);
        setBreakdownError(null);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [enlargedBreakdown, savingBreakdown]);

  const handleCopyBreakdownShot = async (sceneId: string, shotIdx: number, text: string) => {
    const key = `${sceneId}:${shotIdx}`;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedShotKey(key);
      setTimeout(() => setCopiedShotKey((k) => (k === key ? null : k)), 1500);
    } catch (err) {
      console.error("Failed to copy breakdown text:", err);
    }
  };

  const handleEditBreakdown = async (scene: SceneResponse) => {
    const sourceBreakdown = scene.script_breakdown ?? [];
    setBreakdownDraft(sourceBreakdown.map((item) => ({ ...item })));
    setScreenplayCharacterAssets([]);
    setScreenplayPropAssets([]);
    setBreakdownError(null);
    setBreakdownSaveResult(null);
    setEditingBreakdownSceneId(scene.id);
    setEnlargedBreakdown(scene.id);
    setLoadingBreakdownAssets(true);
    try {
      const assets = await fetchAssets(projectId);
      const characterIndex = indexScreenplayCharacters(assets);
      setScreenplayCharacterAssets(
        assets.filter((asset) => asset.type === "character" && !!asset.primary_image)
      );
      setScreenplayPropAssets(
        assets.filter((asset) => asset.type === "prop" && !!asset.primary_image)
      );
      setBreakdownDraft(sourceBreakdown.map((item) => {
        if (Array.isArray(item.character_asset_ids)) {
          return { ...item, character_asset_ids: [...item.character_asset_ids] };
        }
        const matchedIds = suggestScreenplayCharacterIds(item, characterIndex);
        return matchedIds.length > 0
          ? { ...item, character_asset_ids: matchedIds }
          : { ...item };
      }));
    } catch (err) {
      setBreakdownError("Could not load character assets: " + (err instanceof Error ? err.message : "Unknown error"));
    } finally {
      setLoadingBreakdownAssets(false);
    }
  };

  const handleBreakdownCharacterAssetsChange = (index: number, assetIds: string[]) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index ? { ...item, character_asset_ids: assetIds } : item
    ));
  };

  const handleBreakdownPropAssetsChange = (index: number, assetIds: string[]) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index ? { ...item, prop_asset_ids: assetIds } : item
    ));
  };

  const handleBreakdownDurationChange = (index: number, value: string) => {
    const duration = value.trim() === "" ? null : Number(value);
    if (duration !== null && (!Number.isFinite(duration) || duration < 1 || duration > 30)) return;
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index ? { ...item, duration_seconds: duration } : item
    ));
  };

  const importedTextSnapshot = (item: SceneScriptBreakdownShot) =>
    item.imported_source ?? {
      action: item.action,
      action_lines: item.action_lines ? [...item.action_lines] : undefined,
      dialogue: item.dialogue,
      dialogue_blocks: item.dialogue_blocks?.map((block) => ({ ...block })),
      transition: item.transition,
      description: item.description,
    };

  const handleBreakdownActionChange = (index: number, value: string) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index
        ? {
            ...item,
            imported_source: importedTextSnapshot(item),
            action: value,
            action_lines: value ? value.split(/\r?\n/) : [],
            description: "",
          }
        : item
    ));
  };

  const handleBreakdownDialogueBlockChange = (
    index: number,
    blockIndex: number,
    field: "parenthetical" | "text",
    value: string,
  ) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) => {
      if (itemIndex !== index) return item;
      const blocks = [...(item.dialogue_blocks ?? [])];
      const block = blocks[blockIndex];
      if (!block) return item;
      blocks[blockIndex] = field === "parenthetical"
        ? { ...block, parenthetical: value || null }
        : { ...block, text: value };
      return {
        ...item,
        imported_source: importedTextSnapshot(item),
        dialogue_blocks: blocks,
        dialogue: blocks
          .filter((entry) => entry.text.trim() || entry.parenthetical?.trim())
          .map((entry) =>
            entry.parenthetical
              ? entry.character + "\n(" + entry.parenthetical + ")\n" + entry.text
              : entry.character + "\n" + entry.text
          ).join("\n\n"),
        description: "",
      };
    }));
  };

  const handleBreakdownPlainDialogueChange = (index: number, value: string) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index
        ? {
            ...item,
            imported_source: importedTextSnapshot(item),
            dialogue: value,
            dialogue_blocks: [],
            description: "",
          }
        : item
    ));
  };

  const handleBreakdownTransitionChange = (index: number, value: string) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index
        ? {
            ...item,
            imported_source: importedTextSnapshot(item),
            transition: value.trim() ? value : null,
            description: "",
          }
        : item
    ));
  };

  const handleRestoreImportedText = (index: number) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) => {
      if (itemIndex !== index || !item.imported_source) return item;
      const source = item.imported_source;
      return {
        ...item,
        action: source.action ?? "",
        action_lines: [...(source.action_lines ?? [])],
        dialogue: source.dialogue ?? "",
        dialogue_blocks: source.dialogue_blocks?.map((block) => ({ ...block })) ?? [],
        transition: source.transition ?? null,
        description: source.description ?? "",
      };
    }));
  };

  const handleBreakdownFieldChange = (
    index: number,
    field: "name" | "shot_type" | "visual_direction",
    value: string,
  ) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex === index
        ? {
            ...item,
            [field]: value,
            ...(field === "visual_direction" ? { description: "" } : {}),
          }
        : item
    ));
  };

  const handleBreakdownCameraMovementChange = (index: number, preset: string) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex !== index
        ? item
        : {
            ...item,
            camera_movement: preset
              ? { preset, intensity: item.camera_movement?.intensity ?? 1 }
              : null,
          }
    ));
  };

  const handleBreakdownCameraIntensityChange = (index: number, intensity: number) => {
    setBreakdownDraft((current) => current.map((item, itemIndex) =>
      itemIndex !== index || !item.camera_movement
        ? item
        : { ...item, camera_movement: { ...item.camera_movement, intensity } }
    ));
  };

  const handleCloseBreakdown = () => {
    if (savingBreakdown) return;
    setEnlargedBreakdown(null);
    setFocusedPlanIndex(null);
    setEditingBreakdownSceneId(null);
    setBreakdownError(null);
  };

  const handleSaveBreakdown = async (scene: SceneResponse) => {
    setSavingBreakdown(true);
    setBreakdownError(null);
    try {
      const result = await updateSceneScriptBreakdown(projectId, scene.id, breakdownDraft);
      await refreshSceneAndShots();
      setBreakdownSaveResult({
        sceneId: scene.id,
        shotsSynced: result.shots_synced,
        overridesPreserved: result.shot_overrides_preserved,
      });
      setEditingBreakdownSceneId(null);
      setEnlargedBreakdown(null);
      setFocusedPlanIndex(null);
    } catch (err) {
      setBreakdownError(err instanceof Error ? err.message : "Could not save the storyboard plan");
    } finally {
      setSavingBreakdown(false);
    }
  };

  const createDraftShotsForScene = async (
    scene: SceneResponse,
    onProgress?: (current: number, total: number) => void,
  ): Promise<{ created: number; skipped: number; linked: number; removed: number; failures: string[] }> => {
    const breakdown = scene.script_breakdown ?? [];
    let created = 0;
    let skipped = 0;
    let linked = 0;
    let removed = 0;
    const failures: string[] = [];
    if (breakdown.length === 0) return { created, skipped, linked, removed, failures };

    const shotTypeOptions = new Set(SCREENPLAY_SHOT_TYPES.map((item) => item.value));
    const draftKey = (name: string, description: string) =>
      JSON.stringify([name.trim(), description.trim()]);

    let existingShotsByBreakdownIndex: Map<number, ShotResponse>;
    let legacyShotsByKey: Map<string, ShotResponse[]>;
    try {
      const existingShots = await fetchShots(projectId, scene.id);
      existingShotsByBreakdownIndex = new Map();
      legacyShotsByKey = new Map();
      for (const shot of existingShots) {
        if (typeof shot.script_breakdown_index === "number") {
          existingShotsByBreakdownIndex.set(shot.script_breakdown_index, shot);
          continue;
        }
        const key = draftKey(shot.name, shot.description);
        const matchingShots = legacyShotsByKey.get(key) ?? [];
        matchingShots.push(shot);
        legacyShotsByKey.set(key, matchingShots);
      }
    } catch (err) {
      failures.push("Could not load existing shots: " + (err instanceof Error ? err.message : "Unknown error"));
      return { created, skipped, linked, removed, failures };
    }

    for (const [index, item] of breakdown.entries()) {
      onProgress?.(index + 1, breakdown.length);
      const name = item.name?.trim() || "Shot " + (index + 1);
      const action = item.action_lines?.length
        ? item.action_lines.filter(Boolean).join("\n")
        : item.action || "";
      const rawDialogueBlocks = item.dialogue_blocks ?? [];
      const dialogueBlocks = rawDialogueBlocks
        .filter((block) => block.text.trim() || block.parenthetical?.trim())
        .map((block) =>
          block.parenthetical
            ? block.character + "\n(" + block.parenthetical + ")\n" + block.text
            : block.character + "\n" + block.text
        );
      const dialogue = rawDialogueBlocks.length > 0
        ? dialogueBlocks.join("\n\n")
        : item.dialogue || "";
      const visualDirection = item.visual_direction?.trim() || "";
      const description = [
        action,
        dialogue,
        item.transition ? "Transition: " + item.transition : "",
        visualDirection ? "Visual direction: " + visualDirection : "",
      ].filter(Boolean).join("\n\n").trim() || item.description || name;
      const key = draftKey(name, description);
      const existingShot =
        existingShotsByBreakdownIndex.get(index) ??
        legacyShotsByKey.get(key)?.shift();
      if (existingShot) {
        skipped += 1;
        try {
          const synced = await syncShotScreenplayAssets(projectId, existingShot.id, scene.id, index);
          linked += synced.linked;
          removed += synced.removed;
        } catch (err) {
          failures.push(name + ": could not update screenplay references: " + (err instanceof Error ? err.message : "Unknown error"));
        }
        continue;
      }

      const shotType = shotTypeOptions.has(item.shot_type) ? item.shot_type : "medium";
      try {
        const newShot = await createShot(
          projectId, name, description, scene.id, shotType, false, undefined, index,
          item.camera_movement ?? undefined, item.duration_seconds ?? undefined
        );
        existingShotsByBreakdownIndex.set(index, newShot);
        created += 1;
      } catch (err) {
        failures.push(name + ": " + (err instanceof Error ? err.message : "Could not create shot"));
      }
    }
    return { created, skipped, linked, removed, failures };
  };

  const handleCreateDraftShots = async (scene: SceneResponse) => {
    if (!(scene.script_breakdown?.length) || creatingDraftShotsSceneId) return;
    setCreatingDraftShotsSceneId(scene.id);
    const result = await createDraftShotsForScene(scene, (current, total) =>
      setDraftShotsProgress(current + "/" + total)
    );
    try {
      setShots(await fetchShots(projectId));
    } catch (err) {
      result.failures.push("Could not refresh the storyboard: " + (err instanceof Error ? err.message : "Unknown error"));
    }
    setCreatingDraftShotsSceneId(null);
    setDraftShotsProgress("");
    const summary = "Created " + result.created + " draft shot(s); skipped " + result.skipped +
      " matching shot(s); added or refreshed " + result.linked + " reference(s) and removed " + result.removed + ".";
    alert(result.failures.length > 0 ? summary + "\n" + result.failures.slice(0, 5).join("\n") : summary);
  };

  const handleCreateAllDraftShots = async () => {
    const screenplayScenes = scenes.filter((scene) => (scene.script_breakdown?.length ?? 0) > 0);
    if (!screenplayScenes.length || creatingDraftShotsSceneId) return;
    setCreatingDraftShotsSceneId("__all__");
    let created = 0;
    let skipped = 0;
    let linked = 0;
    let removed = 0;
    const failures: string[] = [];

    for (const [sceneIndex, scene] of screenplayScenes.entries()) {
      const sceneProgress = (current: number, total: number) =>
        setDraftShotsProgress((sceneIndex + 1) + "/" + screenplayScenes.length + " · " + current + "/" + total);
      const result = await createDraftShotsForScene(scene, sceneProgress);
      created += result.created;
      skipped += result.skipped;
      linked += result.linked;
      removed += result.removed;
      failures.push(...result.failures.map((failure) => scene.name + ": " + failure));
    }

    try {
      setShots(await fetchShots(projectId));
    } catch (err) {
      failures.push("Could not refresh the storyboard: " + (err instanceof Error ? err.message : "Unknown error"));
    }
    setCreatingDraftShotsSceneId(null);
    setDraftShotsProgress("");
    const summary = "Created " + created + " draft shot(s); skipped " + skipped +
      " matching shot(s); added or refreshed " + linked + " reference(s) and removed " + removed + ".";
    alert(failures.length > 0 ? summary + "\n" + failures.slice(0, 8).join("\n") : summary);
  };

  const [syncingSceneId, setSyncingSceneId] = useState<string | null>(null);

  const handleRetentionChange = async (sceneId: string, assetId: string, retention: string) => {
    try {
      await updateSceneReferenceRetention(projectId, sceneId, assetId, retention);
      await refreshSceneAndShots();
    } catch (err) {
      console.error("Failed to update retention:", err);
    }
  };

  const handleSyncRecipe = async (sceneId: string) => {
    setSyncingSceneId(sceneId);
    try {
      await syncSceneRecipeToShots(projectId, sceneId);
      await refreshSceneAndShots();
    } catch (err) {
      console.error("Failed to sync recipe to shots:", err);
    } finally {
      setSyncingSceneId(null);
    }
  };

  const handleCreate = async () => {
    if (!newName.trim()) return;
    await createScene(projectId, newName, newDesc);
    setNewName("");
    setNewDesc("");
    setShowCreate(false);
    await refresh();
  };

  const handleDeleteClick = (sceneId: string) => {
    setDeleteConfirm(sceneId);
    setDeleteArmed(false);
  };

  const handleDeleteConfirm = async (sceneId: string) => {
    if (!deleteArmed) {
      setDeleteArmed(true);
      return;
    }
    await deleteScene(projectId, sceneId);
    setDeleteConfirm(null);
    setDeleteArmed(false);
    if (selectedSceneId === sceneId) setSelectedSceneId(null);
    await refresh();
    // Refresh shots so the storyboard grid removes deleted shots
    const updatedShots = await fetchShots(projectId);
    setShots(updatedShots);
  };

  const handleDeleteCancel = () => {
    setDeleteConfirm(null);
    setDeleteArmed(false);
  };

  const handleBulkDelete = async () => {
    if (!bulkDeleteArmed) {
      setBulkDeleteArmed(true);
      return;
    }
    setBulkDeleting(true);
    try {
      await deleteAllScenes(projectId);
      setBulkDeleteOpen(false);
      setBulkDeleteArmed(false);
      setSelectedSceneId(null);
      await refresh();
      // Clear the storyboard
      setShots([]);
    } catch (err) {
      console.error("Failed to delete all scenes:", err);
    } finally {
      setBulkDeleting(false);
    }
  };

  const handleBulkDeleteCancel = () => {
    setBulkDeleteOpen(false);
    setBulkDeleteArmed(false);
  };

  const selectedScene = scenes.find((s) => s.id === selectedSceneId);
  const recipeAssetIds = new Set((selectedScene?.reference_assets || []).map((a) => a.asset_id));

  const handleRemoveRecipeAsset = async (assetId: string) => {
    if (!selectedScene) return;
    try {
      await removeSceneReferenceAsset(projectId, selectedScene.id, assetId);
      await refreshSceneAndShots();
    } catch (err) {
      alert(err instanceof Error ? err.message : "Failed to remove recipe asset");
    }
  };

  const selectedAsset = assets.find((asset) => asset.id === selectedAssetId) ?? null;

  const handleAddSelectedAsset = async (scene: SceneResponse) => {
    if (!selectedAsset || addingRecipeAssetId) return;
    const existingAssetIds = new Set((scene.reference_assets || []).map((asset) => asset.asset_id));
    if (existingAssetIds.has(selectedAsset.id)) return;

    setAddingRecipeAssetId(selectedAsset.id);
    try {
      await addSceneReferenceAsset(projectId, scene.id, {
        asset_id: selectedAsset.id,
        asset_type: selectedAsset.type,
        asset_name: selectedAsset.name,
        image_path: selectedAsset.primary_image || null,
      });
      await refreshSceneAndShots();
    } catch (err) {
      alert(err instanceof Error ? err.message : "Failed to add asset to scene");
    } finally {
      setAddingRecipeAssetId(null);
    }
  };

  return (
    <div className={`h-full min-w-0 w-full border-r border-studio-border shrink-0 bg-studio-panel/30 transition-all duration-200 ${collapsed ? "lg:w-10" : "lg:w-64"} overflow-hidden`}>
      <div className="flex items-center justify-between p-2">
        {!collapsed && (
          <h2 className="text-xs font-semibold text-studio-muted uppercase tracking-wider">Scenes</h2>
        )}
        <div className="flex items-center gap-1">
          {!collapsed && (
            <>
              <button
                onClick={() => setShowCreate(!showCreate)}
                className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                title="New scene"
              >
                <Plus className="w-4 h-4" />
              </button>
              {scenes.length > 0 && (
                <button
                  onClick={() => { setBulkDeleteOpen(true); setBulkDeleteArmed(false); }}
                  disabled={creatingDraftShotsSceneId !== null}
                  className="p-1.5 rounded-lg hover:bg-studio-danger/20 text-studio-muted hover:text-studio-danger transition-colors disabled:opacity-40"
                  title="Delete all scenes (discard entire screenplay)"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              )}
            </>
          )}
          <button
            onClick={() => setCollapsed(!collapsed)}
            className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
            title={collapsed ? "Expand scenes" : "Collapse scenes"}
          >
            {collapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
          </button>
        </div>
      </div>

      {collapsed ? (
        <div className="flex flex-col items-center gap-2 pt-2">
          <Film className="w-4 h-4 text-studio-muted/50" />
          {scenes.length > 0 && (
            <span className="text-[9px] text-studio-muted/50 vertical-text">{scenes.length}</span>
          )}
        </div>
      ) : (
        <div className="overflow-y-auto px-3 pb-3" style={{ maxHeight: "calc(100% - 48px)" }}>

      {bulkDeleteOpen && (
        <div className="mb-3 p-3 bg-studio-danger/10 border border-studio-danger/30 rounded-xl animate-fade-in space-y-2">
          <div className="flex items-start gap-2">
            <Trash2 className="w-4 h-4 text-studio-danger shrink-0 mt-0.5" />
            <div>
              <p className="text-[11px] font-semibold text-studio-danger">Delete all {scenes.length} scenes?</p>
              <p className="text-[10px] text-studio-muted mt-0.5 leading-relaxed">
                This permanently deletes every scene, all shots, storyboard frames, and video files in this project. This cannot be undone.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleBulkDelete}
              disabled={bulkDeleting}
              className={`flex-1 px-2 py-1.5 text-[10px] font-medium rounded-lg transition-all disabled:opacity-50 ${
                bulkDeleteArmed
                  ? "bg-studio-danger text-white hover:bg-red-600"
                  : "bg-studio-danger/20 text-studio-danger hover:bg-studio-danger/30 border border-studio-danger/40"
              }`}
            >
              {bulkDeleting ? "Deleting..." : bulkDeleteArmed ? "Click again to confirm deletion" : "Delete all scenes & shots"}
            </button>
            <button
              onClick={handleBulkDeleteCancel}
              className="px-2 py-1.5 text-[10px] font-medium rounded-lg bg-studio-panel hover:bg-studio-panelHover text-studio-muted border border-studio-border transition-all"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {showCreate && (
        <div className="mb-3 p-3 bg-studio-panel rounded-xl border border-studio-border animate-fade-in">
          <input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Scene name..."
            className="w-full bg-studio-bg border border-studio-border rounded-lg p-2 text-xs mb-2 focus:border-studio-accent focus:ring-2 focus:ring-studio-accent/20 focus:outline-none"
            onKeyDown={(e) => e.key === "Enter" && handleCreate()}
          />
          <textarea
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            placeholder="Description..."
            rows={2}
            className="w-full bg-studio-bg border border-studio-border rounded-lg p-2 text-xs mb-2 focus:border-studio-accent focus:ring-2 focus:ring-studio-accent/20 focus:outline-none resize-none"
          />
          <button
            onClick={handleCreate}
            className="w-full py-1.5 bg-studio-accent hover:bg-studio-accentHover text-white text-xs font-medium rounded-lg transition-colors"
          >
            Create Scene
          </button>
        </div>
      )}

      {scenes.some((scene) => (scene.script_breakdown?.length ?? 0) > 0) && (
        <button
          type="button"
          onClick={() => void handleCreateAllDraftShots()}
          data-guide="create-drafts"
          disabled={creatingDraftShotsSceneId !== null || bulkDeleteOpen || deleteConfirm !== null}
          className="mb-2 w-full flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg border border-studio-accent/30 bg-studio-accent/10 text-studio-accent text-[10px] font-medium hover:bg-studio-accent/20 disabled:opacity-50 transition-colors"
          title="Create draft storyboard shots from every imported scene; matching shots are skipped and no images are generated."
        >
          {creatingDraftShotsSceneId === "__all__" ? <Loader2 className="w-3 h-3 animate-spin" /> : <Clapperboard className="w-3 h-3" />}
          {creatingDraftShotsSceneId === "__all__" ? "Creating draft shots " + draftShotsProgress : "Add draft shots from all screenplay scenes"}
        </button>
      )}

      <div className="space-y-2">
        {scenes.map((scene) => {
          const TimeIcon = TIME_OF_DAY_ICONS[scene.time_of_day] || Sun;
          const isSelected = selectedSceneId === scene.id;
          const breakdownCount = scene.script_breakdown?.length ?? 0;
          return (
            <div key={scene.id}>
              <div
                onClick={() => setSelectedSceneId(isSelected ? null : scene.id)}
                className={`group relative p-2.5 rounded-xl border cursor-pointer transition-all ${
                  isSelected
                    ? "border-studio-accent bg-studio-accent/10"
                    : "border-studio-border hover:border-studio-accent/40 hover:bg-studio-panel/50"
                }`}
              >
                <div className="flex items-start gap-2.5">
                  <div className="w-8 h-8 rounded-lg bg-studio-bg flex items-center justify-center shrink-0">
                    <TimeIcon className="w-4 h-4 text-studio-muted" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium truncate">{scene.name}</p>
                    <p className="text-[10px] text-studio-muted truncate">{scene.mood} · {scene.time_of_day}</p>
                    {scene.defaults?.hero_cast_id && (
                      <p className="text-[10px] text-studio-accent/70 mt-0.5">Hero set</p>
                    )}
                    {breakdownCount > 0 && (
                      <p className="text-[10px] text-studio-muted/70 mt-0.5 flex items-center gap-1">
                        <Clapperboard className="w-2.5 h-2.5" />
                        {breakdownCount} script shot{breakdownCount === 1 ? "" : "s"}
                      </p>
                    )}
                  </div>
                  <button
                    onClick={(e) => { e.stopPropagation(); handleDeleteClick(scene.id); }}
                    disabled={creatingDraftShotsSceneId !== null}
                    className="opacity-0 group-hover:opacity-100 p-1 rounded-lg hover:bg-studio-danger/20 text-studio-danger transition-all disabled:opacity-40"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              </div>

              {deleteConfirm === scene.id && (
                <div className="mt-1 p-3 bg-studio-danger/10 border border-studio-danger/30 rounded-xl animate-fade-in space-y-2">
                  <div className="flex items-start gap-2">
                    <Trash2 className="w-4 h-4 text-studio-danger shrink-0 mt-0.5" />
                    <div>
                      <p className="text-[11px] font-semibold text-studio-danger">Delete "{scene.name}"?</p>
                      <p className="text-[10px] text-studio-muted mt-0.5 leading-relaxed">
                        This will permanently delete the scene, all its shots, storyboard frames, and video files. This cannot be undone.
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => handleDeleteConfirm(scene.id)}
                      className={`flex-1 px-2 py-1.5 text-[10px] font-medium rounded-lg transition-all ${
                        deleteArmed
                          ? "bg-studio-danger text-white hover:bg-red-600"
                          : "bg-studio-danger/20 text-studio-danger hover:bg-studio-danger/30 border border-studio-danger/40"
                      }`}
                    >
                      {deleteArmed ? "Click again to confirm deletion" : "Delete scene & all shots"}
                    </button>
                    <button
                      onClick={handleDeleteCancel}
                      className="px-2 py-1.5 text-[10px] font-medium rounded-lg bg-studio-panel hover:bg-studio-panelHover text-studio-muted border border-studio-border transition-all"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {isSelected && (
                <div className="mt-1 ml-2 p-3 bg-studio-panel rounded-xl border border-studio-border/50 animate-fade-in space-y-3">
                  {/* Recipe Assets - drag and drop */}
                  <div>
                    <div className="flex items-center justify-between gap-2 mb-1.5">
                      <label className="text-[10px] text-studio-muted uppercase tracking-wider flex items-center gap-1">
                        <Layers className="w-3 h-3" /> Recipe Assets
                      </label>
                      <div className="flex items-center gap-1.5 lg:hidden">
                        {selectedAsset ? (
                          <>
                            <span className="max-w-[8rem] truncate text-[9px] text-studio-muted" title={selectedAsset.name}>
                              Selected: {selectedAsset.name}
                            </span>
                            <button
                              type="button"
                              data-mobile-action="add-selected-asset-to-scene"
                              onClick={() => void handleAddSelectedAsset(scene)}
                              disabled={addingRecipeAssetId !== null || recipeAssetIds.has(selectedAsset.id)}
                              className="shrink-0 rounded-md border border-studio-accent/40 bg-studio-accent/10 px-2 py-1 text-[9px] font-medium text-studio-accent hover:bg-studio-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              {addingRecipeAssetId === selectedAsset.id
                                ? "Adding..."
                                : recipeAssetIds.has(selectedAsset.id)
                                  ? "Already in scene"
                                  : "Add to scene"}
                            </button>
                          </>
                        ) : (
                          <span className="text-[9px] text-studio-muted/70">Select an asset in the Assets tab first</span>
                        )}
                      </div>
                    </div>
                    <div
                      onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; setDragOverRecipe(true); }}
                      onDragLeave={() => setDragOverRecipe(false)}
                      onDrop={(e) => {
                        e.preventDefault();
                        setDragOverRecipe(false);
                        try {
                          const data = JSON.parse(e.dataTransfer.getData("application/json"));
                          if (data.id && !recipeAssetIds.has(data.id)) {
                            addSceneReferenceAsset(projectId, scene.id, {
                              asset_id: data.id,
                              asset_type: data.type,
                              asset_name: data.name,
                              image_path: data.primary_image || null,
                            }).then(refreshSceneAndShots);
                          }
                        } catch {}
                      }}
                      className={`min-h-[60px] rounded-lg border-2 border-dashed p-2 transition-all ${
                        dragOverRecipe
                          ? "border-studio-accent bg-studio-accent/10"
                          : "border-studio-border bg-studio-bg/50"
                      }`}
                    >
                      {(scene.reference_assets || []).length > 0 ? (
                        <div className="space-y-1.5">
                          <div className="grid grid-cols-2 gap-1.5">
                            {(scene.reference_assets || []).map((ref) => {
                              const retention = ref.retention || "fully_preserved";
                              return (
                                <div key={ref.asset_id} className="group flex flex-col bg-studio-bg rounded-lg border border-studio-border text-[10px] overflow-hidden">
                                  <div className="flex items-center gap-1 px-1.5 py-1">
                                    {ref.image_path && <img src={ref.image_path} alt="" className="w-6 h-6 rounded object-cover shrink-0" />}
                                    <span className="truncate flex-1">{ref.asset_name}</span>
                                    <span className="text-[8px] text-studio-muted capitalize shrink-0">{ref.asset_type}</span>
                                  </div>
                                  <div className="flex items-center gap-1 px-1.5 pb-1">
                                    <select
                                      value={retention}
                                      onChange={(e) => handleRetentionChange(scene.id, ref.asset_id, e.target.value)}
                                      className="text-[9px] px-1.5 py-1 bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors border border-studio-border rounded cursor-pointer focus:outline-none flex-1 min-w-0"
                                      title="How closely the AI should follow this reference"
                                    >
                                      <option value="fully_preserved">Full keep</option>
                                      <option value="partially_preserved">Partial</option>
                                      <option value="attribute_transfer">Transfer</option>
                                      <option value="weak_reference">Weak ref</option>
                                    </select>
                                    <button
                                      onClick={() => handleRemoveRecipeAsset(ref.asset_id)}
                                      className="p-1 rounded bg-red-500/20 hover:bg-red-500/40 text-red-400 transition-all shrink-0"
                                      title="Remove from recipe"
                                    >
                                      <X className="w-3 h-3" />
                                    </button>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                          {/* Sync to shots button */}
                          <button
                            onClick={() => handleSyncRecipe(scene.id)}
                            disabled={syncingSceneId === scene.id}
                            className="flex items-center gap-1.5 px-2 py-1 text-[10px] font-medium rounded-lg bg-studio-accent/10 border border-studio-accent/30 text-studio-accent hover:bg-studio-accent/20 disabled:opacity-50 disabled:cursor-not-allowed transition-colors w-full justify-center"
                            title="Reapply the current scene recipe while preserving shot-specific references"
                          >
                            <RefreshCw className={`w-3 h-3 ${syncingSceneId === scene.id ? "animate-spin" : ""}`} />
                            {syncingSceneId === scene.id ? "Syncing..." : "Sync recipe to shots"}
                          </button>
                        </div>
                      ) : (
                        <div className="flex flex-col items-center justify-center py-3 text-center">
                          <Layers className={`w-5 h-5 mb-1 ${dragOverRecipe ? "text-studio-accent" : "text-studio-muted/40"}`} />
                          <p className={`hidden text-[10px] lg:block ${dragOverRecipe ? "text-studio-accent" : "text-studio-muted"}`}>
                            {dragOverRecipe ? "Drop to add to recipe" : "Drag assets here to build the recipe"}
                          </p>
                          <p className="text-center text-[10px] text-studio-muted lg:hidden">
                            Select an asset in Assets, then add it here
                          </p>
                        </div>
                      )}
                    </div>
                  </div>

                  <div>
                    <label className="text-[10px] text-studio-muted uppercase tracking-wider mb-1 block">Time of Day</label>
                    <div className="flex flex-wrap gap-1">
                      {TIMES.map((t) => {
                        const TimeIcon = TIME_OF_DAY_ICONS[t] || Sun;
                        return (
                          <button
                            key={t}
                            onClick={() => updateScene(projectId, scene.id, { time_of_day: t }).then(refresh)}
                            className={`flex items-center gap-1 px-2 py-1 text-[10px] rounded-lg border transition-all ${
                              scene.time_of_day === t
                                ? "border-studio-accent bg-studio-accent/15 text-studio-accent"
                                : "border-studio-border text-studio-muted hover:text-studio-text hover:border-studio-accent/40"
                            }`}
                          >
                            <TimeIcon className="w-2.5 h-2.5" />
                            {t.replace("_", " ")}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  <div>
                    <label className="text-[10px] text-studio-muted uppercase tracking-wider mb-1 block">Mood</label>
                    <div className="flex flex-wrap gap-1">
                      {MOODS.map((m) => (
                        <button
                          key={m}
                          onClick={() => updateScene(projectId, scene.id, { mood: m }).then(refresh)}
                          className={`px-2 py-1 text-[10px] rounded-lg border transition-all capitalize ${
                            scene.mood === m
                              ? "border-studio-accent bg-studio-accent/15 text-studio-accent"
                              : "border-studio-border text-studio-muted hover:text-studio-text hover:border-studio-accent/40"
                          }`}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <label className="text-[10px] text-studio-muted uppercase tracking-wider mb-1 block">Lighting</label>
                    <div className="flex flex-wrap gap-1">
                      {LIGHTINGS.map((l) => (
                        <button
                          key={l.value}
                          onClick={() => updateScene(projectId, scene.id, { lighting: l.value }).then(refresh)}
                          className={`px-2 py-1 text-[10px] rounded-lg border transition-all ${
                            scene.lighting === l.value
                              ? "border-studio-accent bg-studio-accent/15 text-studio-accent"
                              : "border-studio-border text-studio-muted hover:text-studio-text hover:border-studio-accent/40"
                          }`}
                        >
                          {l.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Screenplay Breakdown — reference for manually building shots */}
                  {(scene.script_breakdown?.length ?? 0) > 0 && (
                    <div>
                      <div className="flex items-center justify-between mb-1.5">
                        <label className="text-[10px] text-studio-muted uppercase tracking-wider flex items-center gap-1">
                          <Clapperboard className="w-3 h-3" /> Screenplay Breakdown
                        </label>
                        <div className="flex items-center gap-1">
                          <button
                            onClick={(e) => { e.stopPropagation(); void handleCreateDraftShots(scene); }}
                            disabled={creatingDraftShotsSceneId !== null}
                            className="flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-studio-accent/15 text-studio-muted hover:text-studio-accent transition-colors disabled:opacity-60"
                            title="Create draft shots from this breakdown. Matching shots are reused, and newly available character/location references are linked; no images are generated."
                            aria-label="Create draft shots from screenplay breakdown"
                          >
                            {creatingDraftShotsSceneId === scene.id ? (
                              <>
                                <Loader2 className="w-3 h-3 animate-spin" />
                                <span className="text-[9px]">{draftShotsProgress}</span>
                              </>
                            ) : (
                              <>
                                <Plus className="w-3 h-3" />
                                <span className="text-[9px]">Add shots</span>
                              </>
                            )}
                          </button>
                          <button
                            onClick={(e) => { e.stopPropagation(); void handleEditBreakdown(scene); }}
                            disabled={savingBreakdown || loadingBreakdownAssets}
                            className="px-1.5 py-0.5 rounded hover:bg-studio-accent/15 text-[9px] text-studio-muted hover:text-studio-accent transition-colors disabled:opacity-50"
                            title="Edit shot types, names, visual direction, camera movement, and character references before generation"
                          >
                            Edit plan
                          </button>
                          <button
                            onClick={() => setEnlargedBreakdown(scene.id)}
                            className="p-0.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                            title="Enlarge breakdown for reading"
                          >
                            <Maximize2 className="w-3 h-3" />
                          </button>
                        </div>
                      </div>
                      <p className="text-[9px] text-studio-muted/60 mb-2 leading-relaxed">
                        Use Add shots to create draft entries for the whole scene, or copy an individual entry. Character assets with images are matched by dialogue cue, and location assets by scene heading; rerunning can link images added later to existing drafts. Frames are generated separately.
                      </p>
                      {breakdownSaveResult?.sceneId === scene.id && (
                        <p className="text-[9px] text-green-400 mb-2">
                          <span>Plan saved. Updated linked draft shots: </span>{breakdownSaveResult.shotsSynced}
                          <span>; manual edits preserved on shots: </span>{breakdownSaveResult.overridesPreserved}
                        </p>
                      )}
                      <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                        {scene.script_breakdown!.map((bd, bdIdx) => {
                          const copyKey = `${scene.id}:${bdIdx}`;
                          const isCopied = copiedShotKey === copyKey;
                          const blocks = bd.dialogue_blocks ?? [];
                          const copyText = [
                            bd.action,
                            ...blocks.map((b) =>
                              b.parenthetical
                                ? `${b.character}\n(${b.parenthetical})\n${b.text}`
                                : `${b.character}\n${b.text}`
                            ),
                            bd.camera_movement ? "Camera movement: " + screenplayCameraMovementLabel(bd.camera_movement.preset) + " (" + bd.camera_movement.intensity.toFixed(1) + "x)" : "",
                            bd.duration_seconds != null ? "Shot duration: " + bd.duration_seconds + "s" : "",
                            bd.visual_direction ? "Visual direction: " + bd.visual_direction : "",
                            bd.transition,
                          ].filter(Boolean).join("\n\n") || bd.description || bd.name;
                          return (
                            <div key={bdIdx} className="group/bd rounded-lg bg-studio-bg border border-studio-border p-2.5 font-mono">
                              <div className="flex items-center gap-1.5 mb-1.5">
                                <span className="text-[8px] px-1 py-0.5 rounded bg-studio-accent/10 text-studio-accent uppercase tracking-wide shrink-0">
                                  {bd.shot_type.replace(/_/g, " ")}
                                </span>
                                <span className="text-[10px] font-bold text-studio-text uppercase tracking-wide truncate flex-1">{bd.name}</span>
                                <button
                                  onClick={() => handleCopyBreakdownShot(scene.id, bdIdx, copyText)}
                                  className="p-0.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors shrink-0"
                                  title="Copy shot text to clipboard"
                                >
                                  {isCopied ? <Check className="w-3 h-3 text-green-400" /> : <Copy className="w-3 h-3" />}
                                </button>
                              </div>
                              {/* Action — each paragraph on its own line, screenplay spacing */}
                              {(bd.action_lines?.length ?? 0) > 0 ? (
                                <div className="space-y-1 mb-1.5">
                                  {bd.action_lines!.map((line, li) => (
                                    <p key={li} className="text-[10px] text-studio-text/90 leading-relaxed">{line}</p>
                                  ))}
                                </div>
                              ) : bd.action && (
                                <p className="text-[10px] text-studio-text/90 leading-relaxed mb-1.5">{bd.action}</p>
                              )}
                              {/* Dialogue blocks — screenplay indented format */}
                              {blocks.length > 0 ? (
                                <div className="space-y-1.5">
                                  {blocks.map((b, bi) => (
                                    <div key={bi}>
                                      <p className="text-[10px] font-bold text-studio-text uppercase tracking-wide pl-8">{b.character}</p>
                                      {b.parenthetical && (
                                        <p className="text-[9px] text-studio-muted italic pl-6 -mt-0.5">({b.parenthetical})</p>
                                      )}
                                      <p className="text-[10px] text-studio-text/80 leading-relaxed pl-5 pr-2">{b.text}</p>
                                    </div>
                                  ))}
                                </div>
                              ) : bd.dialogue && (
                                <p className="text-[10px] text-studio-text/80 leading-relaxed whitespace-pre-line">{bd.dialogue}</p>
                              )}
                              {/* Transition — uppercase, right-aligned */}
                              {bd.transition && (
                                <p className="text-[10px] font-bold text-studio-text uppercase tracking-wide text-right mt-1.5">{bd.transition}</p>
                              )}
                              {bd.duration_seconds != null && (
                                <p className="text-[10px] text-studio-accent/90 leading-relaxed mt-1.5">
                                  <span>Shot duration:</span> {bd.duration_seconds}s
                                </p>
                              )}
                              {bd.camera_movement && (
                                <p className="text-[10px] text-studio-accent/90 leading-relaxed mt-1.5">
                                  <span>Camera movement:</span> {screenplayCameraMovementLabel(bd.camera_movement.preset)}
                                  {" · "}{bd.camera_movement.intensity.toFixed(1)}×
                                </p>
                              )}
                              {bd.visual_direction && (
                                <p className="text-[10px] text-studio-accent/90 leading-relaxed mt-1.5"><span>Visual direction:</span> {bd.visual_direction}</p>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {scenes.length === 0 && (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <div className="w-12 h-12 rounded-full bg-studio-border/50 flex items-center justify-center mb-3">
              <Film className="w-6 h-6 text-studio-muted/50" />
            </div>
            <p className="text-xs text-studio-muted">No scenes yet</p>
            <p className="text-xs text-studio-muted/50 mt-1">Create a scene to group shots</p>
          </div>
        )}
        </div>
        </div>
      )}

      {/* Enlarged Screenplay Breakdown — fullscreen reading overlay */}
      {enlargedBreakdown && (() => {
        const scene = scenes.find((s) => s.id === enlargedBreakdown);
        if (!scene || !scene.script_breakdown?.length) return null;
        const isEditingBreakdown = editingBreakdownSceneId === scene.id;
        return (
          <div
            className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in"
            onClick={handleCloseBreakdown}
          >
            <div
              className="bg-studio-panel border border-studio-border rounded-2xl w-full max-w-3xl max-h-[85vh] flex flex-col shadow-2xl"
              onClick={(e) => e.stopPropagation()}
            >
              {/* Header */}
              <div className="flex items-center justify-between p-4 border-b border-studio-border">
                <div className="flex items-center gap-2">
                  <Clapperboard className="w-4 h-4 text-studio-accent" />
                  <div>
                    <h3 className="text-sm font-semibold text-studio-text">{scene.name}</h3>
                    <p className="text-[10px] text-studio-muted">Screenplay Breakdown · {scene.script_breakdown.length} shots</p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {!isEditingBreakdown && (
                    <button type="button" onClick={() => { void handleEditBreakdown(scene); }}
                      className="rounded-lg border border-studio-border px-2.5 py-1.5 text-xs text-studio-muted hover:text-studio-text">
                      Edit plan
                    </button>
                  )}
                  <button
                    onClick={handleCloseBreakdown}
                    disabled={savingBreakdown}
                    className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-text transition-colors disabled:opacity-50"
                    title="Close (Esc)"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>
              {/* Body — screenplay plan editor or reading view */}
              <div className="flex-1 overflow-y-auto p-6 space-y-4">
                {isEditingBreakdown ? (
                  <>
                    <p className="text-xs text-studio-muted leading-relaxed">
                      Edit action, dialogue, performance notes, and transitions; imported text remains available below. Plan changes sync only to linked draft fields that still match the previous plan.
                    </p>
                    <p className="text-xs text-studio-muted/80 leading-relaxed">
                      Saving the plan updates its character and prop references on linked drafts. Manual shot references are preserved.
                    </p>
                    {breakdownError && <p role="alert" className="text-xs text-red-400">{breakdownError}</p>}
                    <div className="space-y-4">
                      {breakdownDraft.map((bd, bdIdx) => {
                        const source = scene.script_breakdown![bdIdx];
                        const originalSource = source.imported_source ?? source;
                        const blocks = originalSource.dialogue_blocks ?? [];
                        return (
                          <div key={bdIdx} ref={bdIdx === focusedPlanIndex ? focusPlanEntry : null}
                            tabIndex={bdIdx === focusedPlanIndex ? -1 : undefined}
                            className="rounded-xl bg-studio-bg border border-studio-border p-4 space-y-3 focus:border-studio-accent">
                            <div className="text-xs font-semibold text-studio-muted">{bdIdx + 1}. {source.name}</div>
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Shot name</span>
                              <input value={bd.name} onChange={(e) => handleBreakdownFieldChange(bdIdx, "name", e.target.value)} disabled={savingBreakdown}
                                className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent disabled:opacity-60" />
                            </label>
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Shot type</span>
                              <select value={bd.shot_type} onChange={(e) => handleBreakdownFieldChange(bdIdx, "shot_type", e.target.value)} disabled={savingBreakdown}
                                className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent disabled:opacity-60">
                                {!SCREENPLAY_SHOT_TYPES.some((type) => type.value === bd.shot_type) && <option value={bd.shot_type}>{bd.shot_type.replace(/_/g, " ")}</option>}
                                {SCREENPLAY_SHOT_TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}
                              </select>
                            </label>
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Action</span>
                              <textarea value={bd.action_lines?.length ? bd.action_lines.join("\n") : bd.action ?? ""}
                                onChange={(e) => handleBreakdownActionChange(bdIdx, e.target.value)}
                                placeholder="Describe action..." rows={4} disabled={savingBreakdown}
                                className="w-full resize-y rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                            </label>
                            {(bd.dialogue_blocks?.length ?? 0) > 0 ? (
                              <div className="space-y-2">
                                <span className="text-xs text-studio-muted">Dialogue</span>
                                {bd.dialogue_blocks!.map((block, blockIndex) => (
                                  <div key={blockIndex} className="rounded-lg border border-studio-border/70 bg-studio-panel/40 p-3 space-y-2">
                                    <div className="text-xs font-semibold text-studio-text">{block.character}</div>
                                    <label className="block space-y-1">
                                      <span className="text-[10px] text-studio-muted">Parenthetical</span>
                                      <input value={block.parenthetical ?? ""}
                                        onChange={(e) => handleBreakdownDialogueBlockChange(bdIdx, blockIndex, "parenthetical", e.target.value)}
                                        placeholder="Stage direction or delivery note..." disabled={savingBreakdown}
                                        className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-xs text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                                    </label>
                                    <label className="block space-y-1">
                                      <span className="text-[10px] text-studio-muted">Dialogue text</span>
                                      <textarea value={block.text}
                                        onChange={(e) => handleBreakdownDialogueBlockChange(bdIdx, blockIndex, "text", e.target.value)}
                                        rows={2} disabled={savingBreakdown}
                                        className="w-full resize-y rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-xs text-studio-text outline-none focus:border-studio-accent disabled:opacity-60" />
                                    </label>
                                  </div>
                                ))}
                              </div>
                            ) : (
                              <label className="block space-y-1">
                                <span className="text-xs text-studio-muted">Dialogue</span>
                                <textarea value={bd.dialogue ?? ""}
                                  onChange={(e) => handleBreakdownPlainDialogueChange(bdIdx, e.target.value)}
                                  placeholder="Dialogue text..." rows={3} disabled={savingBreakdown}
                                  className="w-full resize-y rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                              </label>
                            )}
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Transition</span>
                              <input value={bd.transition ?? ""}
                                onChange={(e) => handleBreakdownTransitionChange(bdIdx, e.target.value)}
                                placeholder="e.g. CUT TO:" disabled={savingBreakdown}
                                className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                            </label>
                            {bd.imported_source && (
                              <button type="button" onClick={() => handleRestoreImportedText(bdIdx)}
                                disabled={savingBreakdown}
                                className="text-[10px] text-studio-muted hover:text-studio-accent disabled:opacity-50">
                                Restore imported text
                              </button>
                            )}
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Camera movement</span>
                              <select value={bd.camera_movement?.preset ?? ""}
                                onChange={(e) => handleBreakdownCameraMovementChange(bdIdx, e.target.value)}
                                disabled={savingBreakdown}
                                className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent disabled:opacity-60">
                                <option value="">Use model default</option>
                                {SCREENPLAY_CAMERA_MOVEMENTS.map((movement) => (
                                  <option key={movement.value} value={movement.value}>{movement.label}</option>
                                ))}
                              </select>
                            </label>
                            {bd.camera_movement && (
                              <label className="block space-y-1">
                                <span className="flex items-center justify-between text-xs text-studio-muted">
                                  <span>Movement intensity</span>
                                  <span>{bd.camera_movement.intensity.toFixed(1)}×</span>
                                </span>
                                <input type="range" min="0.1" max="3" step="0.1"
                                  value={bd.camera_movement.intensity}
                                  onChange={(e) => handleBreakdownCameraIntensityChange(bdIdx, Number(e.target.value))}
                                  disabled={savingBreakdown}
                                  className="w-full accent-studio-accent disabled:opacity-60" />
                              </label>
                            )}
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Shot video duration (seconds)</span>
                              <input type="number" min="1" max="30" step="0.5"
                                value={bd.duration_seconds ?? ""}
                                onChange={(e) => handleBreakdownDurationChange(bdIdx, e.target.value)}
                                placeholder="Use queue default" disabled={savingBreakdown}
                                className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                              <span className="block text-[10px] text-studio-muted/70">Leave blank to use the duration chosen for the scene queue.</span>
                            </label>
                            <div className="space-y-1.5">
                              <span className="text-xs text-studio-muted">Character references</span>
                              {loadingBreakdownAssets ? (
                                <p className="text-xs text-studio-muted">Loading character assets...</p>
                              ) : screenplayCharacterAssets.length === 0 ? (
                                <p className="text-xs text-studio-muted">No character assets with reference images found.</p>
                              ) : (
                                <div className="max-h-36 overflow-y-auto rounded-lg border border-studio-border bg-studio-panel p-2 space-y-1">
                                  {screenplayCharacterAssets.map((asset) => {
                                    const selected = (bd.character_asset_ids ?? []).includes(asset.id);
                                    const sameNameCount = screenplayCharacterAssets.filter(
                                      (candidate) => normalizeScreenplayAssetName(candidate.name) === normalizeScreenplayAssetName(asset.name)
                                    ).length;
                                    return (
                                      <label key={asset.id} className="flex items-center gap-2 rounded px-1.5 py-1 text-xs text-studio-text hover:bg-studio-panelHover">
                                        <input type="checkbox" checked={selected} disabled={savingBreakdown || loadingBreakdownAssets}
                                          onChange={(e) => {
                                            const next = new Set(bd.character_asset_ids ?? []);
                                            if (e.target.checked) next.add(asset.id);
                                            else next.delete(asset.id);
                                            handleBreakdownCharacterAssetsChange(bdIdx, [...next]);
                                          }}
                                          className="accent-studio-accent" />
                                        <span className="min-w-0 flex-1 truncate">{asset.name}</span>
                                        {sameNameCount > 1 && (
                                          <span className="shrink-0 text-[10px] text-studio-muted">
                                            {asset.description?.trim() || asset.id.slice(0, 6)}
                                          </span>
                                        )}
                                      </label>
                                    );
                                  })}
                                </div>
                              )}
                              <p className="text-[10px] text-studio-muted/70">
                                Unique dialogue-name matches are selected automatically. Assets with duplicate names need manual selection.
                              </p>
                            </div>
                            <div className="space-y-1.5">
                              <span className="text-xs text-studio-muted">Prop references</span>
                              {loadingBreakdownAssets ? (
                                <p className="text-xs text-studio-muted">Loading prop assets...</p>
                              ) : screenplayPropAssets.length === 0 ? (
                                <p className="text-xs text-studio-muted">No prop assets with reference images found.</p>
                              ) : (
                                <div className="max-h-36 overflow-y-auto rounded-lg border border-studio-border bg-studio-panel p-2 space-y-1">
                                  {screenplayPropAssets.map((asset) => {
                                    const selected = (bd.prop_asset_ids ?? []).includes(asset.id);
                                    return (
                                      <label key={asset.id} className="flex items-center gap-2 rounded px-1.5 py-1 text-xs text-studio-text hover:bg-studio-panelHover">
                                        <input type="checkbox" checked={selected} disabled={savingBreakdown || loadingBreakdownAssets}
                                          onChange={(e) => {
                                            const next = new Set(bd.prop_asset_ids ?? []);
                                            if (e.target.checked) next.add(asset.id);
                                            else next.delete(asset.id);
                                            handleBreakdownPropAssetsChange(bdIdx, [...next]);
                                          }}
                                          className="accent-studio-accent" />
                                        <span className="min-w-0 flex-1 truncate">{asset.name}</span>
                                      </label>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                            <label className="block space-y-1">
                              <span className="text-xs text-studio-muted">Visual direction</span>
                              <textarea value={bd.visual_direction ?? ""} onChange={(e) => handleBreakdownFieldChange(bdIdx, "visual_direction", e.target.value)}
                                placeholder="Describe framing, camera intent, or performance direction..." rows={3} disabled={savingBreakdown}
                                className="w-full resize-y rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-sm text-studio-text outline-none focus:border-studio-accent placeholder:text-studio-muted/50 disabled:opacity-60" />
                            </label>
                            {(originalSource.action || blocks.length > 0 || originalSource.dialogue || originalSource.transition) && (
                              <details className="rounded-lg border border-studio-border/70 px-3 py-2">
                                <summary className="cursor-pointer text-xs text-studio-muted">Imported screenplay text</summary>
                                <div className="mt-2 space-y-2 text-xs text-studio-text/80">
                                  {originalSource.action_lines?.length
                                    ? <p className="whitespace-pre-line">{originalSource.action_lines.join("\n")}</p>
                                    : originalSource.action && <p className="whitespace-pre-line">{originalSource.action}</p>}
                                  {blocks.map((block, blockIndex) => (
                                    <p key={blockIndex} className="whitespace-pre-line">
                                      <strong>{block.character}</strong>{block.parenthetical ? " (" + block.parenthetical + ")" : ""}<br />{block.text}
                                    </p>
                                  ))}
                                  {!blocks.length && originalSource.dialogue && <p className="whitespace-pre-line">{originalSource.dialogue}</p>}
                                  {originalSource.transition && <p className="font-bold">{originalSource.transition}</p>}
                                </div>
                              </details>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </>
                ) : (
                  <div className="space-y-4 font-mono">
                    {scene.script_breakdown.map((bd, bdIdx) => {
                      const copyKey = scene.id + ":" + bdIdx;
                      const isCopied = copiedShotKey === copyKey;
                      const blocks = bd.dialogue_blocks ?? [];
                      const copyText = [
                        bd.action,
                        ...blocks.map((b) => b.parenthetical ? b.character + "\n(" + b.parenthetical + ")\n" + b.text : b.character + "\n" + b.text),
                        bd.camera_movement ? "Camera movement: " + screenplayCameraMovementLabel(bd.camera_movement.preset) + " (" + bd.camera_movement.intensity.toFixed(1) + "x)" : "",
                        bd.duration_seconds != null ? "Shot duration: " + bd.duration_seconds + "s" : "",
                        bd.visual_direction ? "Visual direction: " + bd.visual_direction : "",
                        bd.transition,
                      ].filter(Boolean).join("\n\n") || bd.description || bd.name;
                      return (
                        <div key={bdIdx} ref={bdIdx === focusedPlanIndex ? focusPlanEntry : null}
                          tabIndex={bdIdx === focusedPlanIndex ? -1 : undefined}
                          className="group/bd rounded-xl bg-studio-bg border border-studio-border p-4 focus:border-studio-accent">
                          <div className="flex items-center gap-2 mb-2">
                            <span className="text-[10px] px-1.5 py-0.5 rounded bg-studio-accent/10 text-studio-accent uppercase tracking-wide shrink-0">{bd.shot_type.replace(/_/g, " ")}</span>
                            <span className="text-sm font-bold text-studio-text uppercase tracking-wide truncate flex-1">{bd.name}</span>
                            <button onClick={() => handleCopyBreakdownShot(scene.id, bdIdx, copyText)}
                              className="p-1 rounded hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors shrink-0" title="Copy shot text to clipboard">
                              {isCopied ? <Check className="w-4 h-4 text-green-400" /> : <Copy className="w-4 h-4" />}
                            </button>
                          </div>
                          {(bd.action_lines?.length ?? 0) > 0 ? (
                            <div className="space-y-2 mb-2">{bd.action_lines!.map((line, li) => <p key={li} className="text-sm text-studio-text/90 leading-relaxed">{line}</p>)}</div>
                          ) : bd.action && <p className="text-sm text-studio-text/90 leading-relaxed mb-2">{bd.action}</p>}
                          {blocks.length > 0 ? (
                            <div className="space-y-3">{blocks.map((b, bi) => (
                              <div key={bi}>
                                <p className="text-sm font-bold text-studio-text uppercase tracking-wide pl-16">{b.character}</p>
                                {b.parenthetical && <p className="text-xs text-studio-muted italic pl-12 -mt-0.5">({b.parenthetical})</p>}
                                <p className="text-sm text-studio-text/80 leading-relaxed pl-10 pr-4">{b.text}</p>
                              </div>
                            ))}</div>
                          ) : bd.dialogue && <p className="text-sm text-studio-text/80 leading-relaxed whitespace-pre-line">{bd.dialogue}</p>}
                          {bd.transition && <p className="text-sm font-bold text-studio-text uppercase tracking-wide text-right mt-3">{bd.transition}</p>}
                          {bd.duration_seconds != null && (
                            <p className="text-sm text-studio-accent/90 leading-relaxed mt-3">
                              <span>Shot duration:</span> {bd.duration_seconds}s
                            </p>
                          )}
                          {bd.camera_movement && (
                            <p className="text-sm text-studio-accent/90 leading-relaxed mt-3">
                              <span>Camera movement:</span> {screenplayCameraMovementLabel(bd.camera_movement.preset)}
                              {" · "}{bd.camera_movement.intensity.toFixed(1)}×
                            </p>
                          )}
                          {bd.visual_direction && <p className="text-sm text-studio-accent/90 leading-relaxed mt-3"><span>Visual direction:</span> {bd.visual_direction}</p>}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
              {isEditingBreakdown && (
                <div className="flex items-center justify-end gap-2 p-4 border-t border-studio-border">
                  <button onClick={handleCloseBreakdown} disabled={savingBreakdown}
                    className="px-3 py-2 rounded-lg text-sm text-studio-muted hover:bg-studio-panelHover disabled:opacity-50">Cancel</button>
                  <button onClick={() => void handleSaveBreakdown(scene)} disabled={savingBreakdown}
                    className="flex items-center gap-2 px-3 py-2 rounded-lg bg-studio-accent text-white text-sm hover:opacity-90 disabled:opacity-50">
                    {savingBreakdown ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
                    {savingBreakdown ? "Saving..." : "Save plan"}
                  </button>
                </div>
              )}
            </div>
          </div>
        );
      })()}
    </div>
  );
}
