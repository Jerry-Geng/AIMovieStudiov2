export const STORYBOARD_FRAME_DURATION_SECONDS = 5;

export interface StoryboardSceneOrder {
  id: string;
  sequence_order?: number | null;
}

export interface StoryboardShotFrame {
  id: string;
  name: string;
  scene_id: string | null;
  sequence_order?: number | null;
  hidden?: boolean;
  frame_image_path?: string | null;
  planned_video_duration_seconds?: number | null;
}

export interface ExistingStoryboardClip {
  id: string;
  sourceType: string;
  sourceId: string;
  sourceUrl: string;
  name: string;
}

export type StoryboardFrameShot = StoryboardShotFrame & {
  scene_id: string;
  frame_image_path: string;
};

export interface StoryboardPreviewPlan {
  orderedShots: StoryboardFrameShot[];
  toAppend: Array<{ shot: StoryboardFrameShot; durationSeconds: number }>;
  toRefresh: Array<{ shot: StoryboardFrameShot; clip: ExistingStoryboardClip }>;
  unchangedCount: number;
}

export function planStoryboardPreview(
  scenes: StoryboardSceneOrder[],
  shots: StoryboardShotFrame[],
  existingClips: ExistingStoryboardClip[],
): StoryboardPreviewPlan {
  const sceneOrder = new Map<string, number>();
  scenes
    .map((scene, index) => ({ scene, index }))
    .sort((a, b) =>
      (a.scene.sequence_order ?? 0) - (b.scene.sequence_order ?? 0) || a.index - b.index,
    )
    .forEach(({ scene }, index) => sceneOrder.set(scene.id, index));

  const hasFrame = (shot: StoryboardShotFrame): shot is StoryboardFrameShot =>
    !shot.hidden
    && typeof shot.scene_id === "string"
    && sceneOrder.has(shot.scene_id)
    && typeof shot.frame_image_path === "string"
    && shot.frame_image_path.length > 0;

  const orderedShots = shots
    .map((shot, index) => ({ shot, index }))
    .filter((item): item is { shot: StoryboardFrameShot; index: number } => hasFrame(item.shot))
    .sort((a, b) =>
      sceneOrder.get(a.shot.scene_id)! - sceneOrder.get(b.shot.scene_id)!
      || (a.shot.sequence_order ?? 0) - (b.shot.sequence_order ?? 0)
      || a.index - b.index,
    )
    .map(({ shot }) => shot);

  const existingBySourceId = new Map(
    existingClips
      .filter((clip) => clip.sourceType === "asset_image" && clip.sourceId.startsWith("storyboard:"))
      .map((clip) => [clip.sourceId, clip]),
  );
  const toAppend: StoryboardPreviewPlan["toAppend"] = [];
  const toRefresh: StoryboardPreviewPlan["toRefresh"] = [];
  let unchangedCount = 0;

  for (const shot of orderedShots) {
    const sourceId = "storyboard:" + shot.id;
    const existing = existingBySourceId.get(sourceId);
    if (!existing) {
      const planned = shot.planned_video_duration_seconds;
      const durationSeconds = typeof planned === "number" && planned >= 1 && planned <= 30
        ? planned
        : STORYBOARD_FRAME_DURATION_SECONDS;
      toAppend.push({ shot, durationSeconds });
      continue;
    }

    const currentName = shot.name + " (Storyboard)";
    if (existing.sourceUrl !== shot.frame_image_path || existing.name !== currentName) {
      toRefresh.push({ shot, clip: existing });
    } else {
      unchangedCount += 1;
    }
  }

  return { orderedShots, toAppend, toRefresh, unchangedCount };
}
