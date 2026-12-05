import type {
  ProjectQueueSceneState, ProjectQueueSnapshot, SceneQueueKind, SceneResponse, SceneScriptBreakdownShot, ShotResponse,
} from "./api";

export type StoryboardStage = "planned" | "needs_frame" | "needs_video" | "needs_review" | "ready_for_native" | "video_ready";

export interface StoryboardQueueActivity {
  kind: SceneQueueKind;
  active?: true;
  error?: string;
}

export interface StoryboardSheetRow {
  key: string;
  scene: SceneResponse | null;
  shot: ShotResponse | null;
  planIndex: number | null;
  name: string;
  shotType: string;
  cameraMovement: string | null;
  plannedSeconds: number | null;
  description: string;
  stage: StoryboardStage;
  queue: StoryboardQueueActivity[];
}

function shotStage(shot: ShotResponse): StoryboardStage {
  const takes = (shot.video_takes ?? []).filter((take) => take.path);
  if (takes.some((take) => take.resolution !== "fast") || (!takes.length && shot.video_clip_path)) {
    return "video_ready";
  }
  if (takes.some((take) => take.approved_for_final)) return "ready_for_native";
  if (takes.length) return "needs_review";
  return shot.frame_image_path ? "needs_video" : "needs_frame";
}

export function projectSceneReportedFailures(scene: ProjectQueueSceneState) {
  const retrying = scene.status === "pending" || scene.status === "running"
    ? new Set(scene.retryShotIds ?? []) : new Set<string>();
  return scene.failedShots.filter((failure) => !retrying.has(failure.shotId));
}

function indexQueueActivity(
  projectId: string, queues: Record<SceneQueueKind, ProjectQueueSnapshot>,
): Map<string, StoryboardQueueActivity[]> {
  const activity = new Map<string, StoryboardQueueActivity[]>();
  for (const kind of ["frame", "video"] as const) {
    const { state, currentQueue } = queues[kind];
    if (state?.projectId !== projectId) continue;

    const byShot = new Map<string, StoryboardQueueActivity>();
    for (const failure of [...state.scenes.flatMap(projectSceneReportedFailures), ...(currentQueue?.failedShots ?? [])]) {
      byShot.set(failure.shotId, { kind, error: failure.error });
    }
    if (state.status === "running" && currentQueue?.status === "running" && currentQueue.activeShotId) {
      byShot.set(currentQueue.activeShotId, { kind, active: true });
    }
    for (const [shotId, entry] of byShot) {
      activity.set(shotId, [...(activity.get(shotId) ?? []), entry]);
    }
  }
  return activity;
}

export function buildStoryboardSheetRows(
  projectId: string, scenes: SceneResponse[], shots: ShotResponse[],
  queues: Record<SceneQueueKind, ProjectQueueSnapshot>,
): StoryboardSheetRow[] {
  const orderedScenes = scenes.filter((scene) => scene.project_id === projectId)
    .sort((a, b) => a.sequence_order - b.sequence_order);
  const byScene = new Map<string | null, ShotResponse[]>();
  const sceneIds = new Set(orderedScenes.map((scene) => scene.id));
  for (const shot of shots) {
    if (shot.project_id !== projectId || shot.hidden) continue;
    const sceneId = shot.scene_id && sceneIds.has(shot.scene_id) ? shot.scene_id : null;
    const list = byScene.get(sceneId) ?? [];
    list.push(shot);
    byScene.set(sceneId, list);
  }
  const activity = indexQueueActivity(projectId, queues);
  const rows: StoryboardSheetRow[] = [];

  for (const scene of [...orderedScenes, null]) {
    const plan = scene?.script_breakdown ?? [];
    const linked = new Set<number>();
    const assigned = byScene.get(scene?.id ?? null) ?? [];
    const makeRow = (shot: ShotResponse | null, planned: SceneScriptBreakdownShot | undefined, index: number | null): StoryboardSheetRow => ({
      key: shot ? "shot:" + shot.id : "plan:" + scene?.id + ":" + index,
      scene,
      shot,
      planIndex: index,
      name: shot?.name || planned?.name || "",
      shotType: shot?.shot_type || planned?.shot_type || "",
      cameraMovement: (shot ? shot.camera_movement?.preset : planned?.camera_movement?.preset) || null,
      plannedSeconds: (shot ? shot.planned_video_duration_seconds : planned?.duration_seconds) ?? null,
      description: shot?.description || planned?.visual_direction || planned?.description || planned?.action || "",
      stage: shot ? shotStage(shot) : "planned",
      queue: shot ? activity.get(shot.id) ?? [] : [],
    });

    for (const shot of assigned.sort((a, b) => a.sequence_order - b.sequence_order)) {
      const index = shot.script_breakdown_index;
      const planIndex = typeof index === "number" && Number.isInteger(index) && index >= 0 && index < plan.length
        ? index : null;
      if (planIndex !== null) linked.add(planIndex);
      rows.push(makeRow(shot, planIndex === null ? undefined : plan[planIndex], planIndex));
    }
    plan.forEach((item, index) => {
      if (!linked.has(index)) rows.push(makeRow(null, item, index));
    });
  }
  return rows;
}

export function filterStoryboardSheetRows(
  rows: StoryboardSheetRow[], filters: { scene: string; stage: string; search: string },
): StoryboardSheetRow[] {
  const query = filters.search.trim().toLowerCase();
  return rows.filter((row) => {
    const scene = row.scene ? "scene:" + row.scene.id : "unassigned";
    if (filters.scene !== "all" && scene !== filters.scene) return false;
    if (filters.stage === "failed") {
      if (!row.queue.some((item) => !item.active)) return false;
    } else if (filters.stage !== "all" && filters.stage !== row.stage) {
      return false;
    }
    return !query || [row.name, row.scene?.name, row.description, row.shotType]
      .some((text) => text?.toLowerCase().includes(query));
  });
}
