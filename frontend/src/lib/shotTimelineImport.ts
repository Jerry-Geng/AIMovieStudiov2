export interface ShotTimelineSource {
  shotId: string;
  sourceId: string;
  sourceUrl: string;
  name: string;
}

export interface ExistingShotTimelineClip {
  id: string;
  sourceType: string;
  sourceId: string;
  sourceUrl: string;
  name: string;
  startTime: number;
  trimInSeconds?: number;
  trimOutSeconds: number | null;
  mediaDurationSeconds?: number | null;
  groupId?: string | null;
}

export interface ShotTimelineImportPlan {
  toAppend: ShotTimelineSource[];
  toUpdate: Array<{ source: ShotTimelineSource; clip: ExistingShotTimelineClip }>;
  unchangedCount: number;
}

function belongsToShot(clip: ExistingShotTimelineClip, shotId: string): boolean {
  if (clip.sourceType === "asset_image") {
    return clip.sourceId === "storyboard:" + shotId;
  }
  return clip.sourceType === "shot"
    && (clip.sourceId === shotId || clip.sourceId.startsWith(shotId + "_"));
}

export function planShotTimelineImports(
  sources: ShotTimelineSource[],
  existingClips: ExistingShotTimelineClip[],
): ShotTimelineImportPlan {
  const toAppend: ShotTimelineSource[] = [];
  const toUpdate: ShotTimelineImportPlan["toUpdate"] = [];
  let unchangedCount = 0;

  for (const source of sources) {
    const matches = existingClips.filter((clip) => belongsToShot(clip, source.shotId));
    const exact = matches.find(
      (clip) => clip.sourceId === source.sourceId && clip.sourceUrl === source.sourceUrl,
    );
    if (exact) {
      unchangedCount += 1;
      continue;
    }

    const existing = matches.find((clip) => clip.sourceType === "shot") ?? matches[0];
    if (existing) {
      toUpdate.push({ source, clip: existing });
    } else {
      toAppend.push(source);
    }
  }

  return { toAppend, toUpdate, unchangedCount };
}
