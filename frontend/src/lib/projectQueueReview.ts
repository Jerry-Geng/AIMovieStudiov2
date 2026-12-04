import type { SceneResponse, ShotResponse } from "@/lib/api";

export interface ProjectFastDraftReview {
  pendingShots: {
    sceneId: string;
    sceneName: string;
    shotId: string;
    shotName: string;
    pendingTakeCount: number;
  }[];
  readyForNativeCount: number;
}

export function getProjectFastDraftReview(
  scenes: SceneResponse[],
  projectShots: ShotResponse[],
): ProjectFastDraftReview {
  const pendingShots: ProjectFastDraftReview["pendingShots"] = [];
  let readyForNativeCount = 0;

  for (const scene of scenes) {
    const sceneShots = projectShots
      .filter((shot) => shot.scene_id === scene.id && !shot.hidden)
      .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0));

    for (const shot of sceneShots) {
      const takes = shot.video_takes || [];
      if (takes.some((take) => take.resolution !== "fast")) continue;
      const fastTakes = takes.filter((take) => take.resolution === "fast");
      if (fastTakes.some((take) => take.approved_for_final)) {
        readyForNativeCount += 1;
        continue;
      }

      const pendingTakeCount = fastTakes.filter((take) => !take.approved_for_final).length;
      if (pendingTakeCount > 0) {
        pendingShots.push({
          sceneId: scene.id,
          sceneName: scene.name,
          shotId: shot.id,
          shotName: shot.name,
          pendingTakeCount,
        });
      }
    }
  }

  return { pendingShots, readyForNativeCount };
}
