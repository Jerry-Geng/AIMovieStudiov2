import type { TimelineClip, TimelineState, TimelineTrack } from "./api";
import { getTimelineAudioTiming } from "./timelineAudio";
import { timelinePictureSpeed } from "./timelineDissolve";

export interface ShotTimelineSource {
  shotId: string;
  sourceId: string;
  sourceUrl: string;
  name: string;
}

type ShotIdentity = Pick<TimelineClip, "sourceType" | "sourceId">;

export interface ShotTimelineImportPlan {
  toAppend: ShotTimelineSource[];
  toUpdate: Array<{ source: ShotTimelineSource; clip: TimelineClip }>;
  unchangedCount: number;
  pinnedCount: number;
}

export function belongsToTimelineShot(clip: ShotIdentity, shotId: string): boolean {
  if (clip.sourceType === "asset_image") {
    return clip.sourceId === "storyboard:" + shotId;
  }
  return clip.sourceType === "shot"
    && (clip.sourceId === shotId || clip.sourceId.startsWith(shotId + "_"));
}

export function planShotTimelineImports(
  sources: ShotTimelineSource[],
  existingClips: TimelineClip[],
): ShotTimelineImportPlan {
  const toAppend: ShotTimelineSource[] = [];
  const toUpdate: ShotTimelineImportPlan["toUpdate"] = [];
  let unchangedCount = 0;
  let pinnedCount = 0;

  for (const source of sources) {
    const matches = existingClips.filter((clip) => belongsToTimelineShot(clip, source.shotId));
    if (!matches.length) {
      toAppend.push(source);
      continue;
    }

    const videos = matches.filter((clip) => clip.sourceType === "shot");
    for (const clip of videos.length ? videos : matches) {
      if (clip.followShotTake === false) pinnedCount++;
      else if (clip.sourceType === "shot" && clip.sourceUrl === source.sourceUrl) unchangedCount++;
      else toUpdate.push({ source, clip });
    }
  }

  return { toAppend, toUpdate, unchangedCount, pinnedCount };
}

export function timelinePictureEnd(tracks: TimelineTrack[]): number {
  return tracks.reduce((end, track) => track.clips.reduce((last, clip) => {
    const { start, duration } = getTimelineAudioTiming(clip);
    return Math.max(last, start + duration / timelinePictureSpeed(clip.speed));
  }, end), 0);
}

function replacementTrim(clip: TimelineClip, duration: number | null) {
  const { trimIn, duration: previousDuration } = getTimelineAudioTiming(clip);
  if (duration !== null && trimIn >= duration) return null;
  const previousOut = trimIn + previousDuration;
  return {
    trimInSeconds: trimIn,
    trimOutSeconds: duration === null ? previousOut : Math.min(previousOut, duration),
    mediaDurationSeconds: duration,
  };
}

function currentName(clip: TimelineClip, source: ShotTimelineSource, audio: boolean): string {
  if (/ \(Storyboard\)$| \(Take [^)]+\)(?: \(Audio\))?$/.test(clip.name)) {
    return source.name + (audio ? " (Audio)" : "");
  }
  return clip.name;
}

export function applyShotTimelineImports(
  timeline: TimelineState,
  plan: ShotTimelineImportPlan,
  durations: ReadonlyMap<string, number | null>,
  makeId: () => string,
) {
  const videoUpdates = new Map<string, TimelineClip>();
  const audioUpdates = new Map<string, TimelineClip>();
  const appendVideo: TimelineClip[] = [];
  const appendAudio: TimelineClip[] = [];
  const audioByGroup = new Map<string, TimelineClip[]>();
  for (const track of timeline.audioTracks) {
    for (const clip of track.clips) {
      if (clip.sourceType !== "shot" || !clip.groupId) continue;
      const linked = audioByGroup.get(clip.groupId) ?? [];
      linked.push(clip);
      audioByGroup.set(clip.groupId, linked);
    }
  }

  let outOfRange = 0;
  let shortenedCount = 0;
  let unknownDurationCount = 0;
  function durationFor(source: ShotTimelineSource) {
    const duration = durations.get(source.sourceUrl);
    return typeof duration === "number" && Number.isFinite(duration) && duration > 0 ? duration : null;
  }
  function replace(clip: TimelineClip, source: ShotTimelineSource, trim: NonNullable<ReturnType<typeof replacementTrim>>, audio: boolean): TimelineClip {
    return {
      ...clip,
      ...trim,
      sourceType: "shot",
      sourceId: source.sourceId,
      sourceUrl: source.sourceUrl,
      name: currentName(clip, source, audio),
      followShotTake: true,
    };
  }
  function companion(video: TimelineClip, source: ShotTimelineSource): TimelineClip {
    return {
      id: makeId(),
      sourceType: video.sourceType,
      sourceId: video.sourceId,
      sourceUrl: video.sourceUrl,
      name: source.name + " (Audio)",
      startTime: video.startTime,
      trimInSeconds: video.trimInSeconds,
      trimOutSeconds: video.trimOutSeconds,
      mediaDurationSeconds: video.mediaDurationSeconds,
      groupId: video.groupId,
      followShotTake: true,
    };
  }

  for (const { source, clip } of plan.toUpdate) {
    const duration = durationFor(source);
    const trim = replacementTrim(clip, duration);
    const linkedAudio = (clip.groupId ? audioByGroup.get(clip.groupId) ?? [] : [])
      .filter((audio) => audio.sourceUrl === clip.sourceUrl && audio.followShotTake !== false);
    const linkedTrims = linkedAudio.map((audio) => replacementTrim(audio, duration));
    if (trim === null || linkedTrims.some((item) => item === null)) {
      outOfRange++;
      continue;
    }

    const updated = replace(clip, source, trim, false);
    if (clip.sourceType === "asset_image" && !linkedAudio.length) {
      updated.groupId = clip.groupId || makeId();
      appendAudio.push(companion(updated, source));
    }
    videoUpdates.set(clip.id, updated);
    linkedAudio.forEach((audio, index) => {
      const audioTrim = linkedTrims[index];
      if (audioTrim) audioUpdates.set(audio.id, replace(audio, source, audioTrim, true));
    });
    const pictureShortened = trim.trimOutSeconds < trim.trimInSeconds + getTimelineAudioTiming(clip).duration;
    const audioShortened = linkedAudio.some((audio, index) => {
      const bounds = linkedTrims[index];
      return bounds !== null && bounds.trimOutSeconds < bounds.trimInSeconds + getTimelineAudioTiming(audio).duration;
    });
    if (pictureShortened || audioShortened) shortenedCount++;
    if (duration === null) unknownDurationCount++;
  }

  let cursor = timelinePictureEnd(timeline.videoTracks);
  for (const source of plan.toAppend) {
    const duration = durationFor(source);
    const video: TimelineClip = {
      id: makeId(), sourceType: "shot", sourceId: source.sourceId, sourceUrl: source.sourceUrl, name: source.name,
      startTime: cursor, trimInSeconds: 0, trimOutSeconds: duration, mediaDurationSeconds: duration,
      groupId: makeId(), followShotTake: true,
    };
    appendVideo.push(video);
    appendAudio.push(companion(video, source));
    cursor += duration ?? 5;
    if (duration === null) unknownDurationCount++;
  }

  const counts = {
    appended: appendVideo.length,
    updated: videoUpdates.size,
    outOfRange,
    shortened: shortenedCount,
    unknownDuration: unknownDurationCount,
  };
  if (!counts.appended && !counts.updated) return { timeline, counts };

  const videoTracks = timeline.videoTracks.length
    ? timeline.videoTracks.map((track, index) => ({
      ...track,
      clips: [
        ...track.clips.map((clip) => videoUpdates.get(clip.id) ?? clip),
        ...(index === 0 ? appendVideo : []),
      ],
    }))
    : [{ id: "v1", name: "V1", type: "video" as const, clips: appendVideo }];

  let audioTracks = timeline.audioTracks.map((track) => ({
    ...track,
    clips: track.clips.map((clip) => audioUpdates.get(clip.id) ?? clip),
  }));
  if (appendAudio.length) {
    const empty = audioTracks.find((track) => !track.clips.length);
    if (empty) {
      audioTracks = audioTracks.map((track) => track.id === empty.id ? { ...track, clips: appendAudio } : track);
    } else {
      const index = 1 + audioTracks.reduce((max, track) => Math.max(max, Number(/^a(\d+)$/.exec(track.id)?.[1] ?? 0)), 0);
      audioTracks.push({ id: `a${index}`, name: `A${index}`, type: "audio", volume: 1, clips: appendAudio });
    }
  }
  return { timeline: { ...timeline, videoTracks, audioTracks }, counts };
}
