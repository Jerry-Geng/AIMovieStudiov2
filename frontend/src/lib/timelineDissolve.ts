import type { TimelineClip } from "./api";

type PictureClip = {
  clip: TimelineClip;
  start: number;
  end: number;
  trimIn: number;
  speed: number;
};

type Span = {
  picture?: PictureClip;
  start: number;
  end: number;
  incoming: number;
  outgoing: number;
};

export type TimelineDissolve = {
  left: PictureClip;
  right: PictureClip;
  start: number;
  cut: number;
  end: number;
};

type DissolveSample = {
  clip: TimelineClip;
  sourceTime: number;
  speed: number;
  moving: boolean;
};

export function timelinePictureSpeed(speed?: number): number {
  return typeof speed === "number" && Number.isFinite(speed) && speed > 0 ? speed : 1;
}

function nonnegative(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

// Match Python round() for FFmpeg's frame allocations, including exact half frames.
function roundFrame(value: number): number {
  const floor = Math.floor(value);
  return value - floor === 0.5 ? floor + (floor % 2) : Math.round(value);
}

export function isTimelinePictureStill(clip: TimelineClip): boolean {
  return clip.sourceType === "asset_image"
    || /\.(png|jpe?g|webp|bmp|gif|tiff|svg|ico)$/i.test(clip.sourceUrl.split("?")[0]);
}

export function planTimelineDissolves(clips: TimelineClip[], fps: number): TimelineDissolve[] {
  if (!clips.some((clip) => clip.transitionOut?.type === "dissolve")) return [];

  const pictures: PictureClip[] = [];
  let legacyEnd = 0;
  for (const clip of clips) {
    if (!clip.sourceUrl) continue;
    const trimIn = nonnegative(clip.trimInSeconds);
    const trimOut = nonnegative(clip.trimOutSeconds);
    const duration = trimOut > trimIn ? trimOut - trimIn : nonnegative(clip.mediaDurationSeconds) || 5;
    const speed = timelinePictureSpeed(clip.speed);
    const seconds = Number.isFinite(clip.startTime) && clip.startTime >= 0 ? clip.startTime : legacyEnd / fps;
    const start = roundFrame(seconds * fps);
    const end = Math.max(start + 1, roundFrame((seconds + duration / speed) * fps));
    pictures.push({ clip, start, end, trimIn, speed });
    legacyEnd = Math.max(legacyEnd, end);
  }

  // Track priority and visible spans follow the exporter. A gap or an obscured
  // edge cannot be the partner for a dissolve.
  const boundaries = [...new Set(pictures.flatMap((picture) => [picture.start, picture.end]))].sort((a, b) => a - b);
  const spans: Span[] = [];
  for (let index = 0; index < boundaries.length - 1; index++) {
    const start = boundaries[index];
    const end = boundaries[index + 1];
    const picture = pictures.find((item) => item.start <= start && start < item.end);
    const previous = spans.at(-1);
    if (previous && previous.picture === picture) previous.end = end;
    else spans.push({ picture, start, end, incoming: 0, outgoing: 0 });
  }

  for (let index = 0; index < spans.length - 1; index++) {
    const left = spans[index];
    const right = spans[index + 1];
    const transitionOut = left.picture?.clip.transitionOut;
    const transitionIn = right.picture?.clip.transitionIn;
    if (
      !left.picture || !right.picture || left.picture.end !== left.end || right.picture.start !== left.end
      || transitionOut?.type !== "dissolve" || transitionIn?.type !== "dissolve"
    ) continue;
    const outSeconds = nonnegative(transitionOut.durationSeconds);
    const inSeconds = nonnegative(transitionIn.durationSeconds);
    if (!outSeconds || !inSeconds) continue;
    left.outgoing = Math.min(left.end - left.start, Math.max(1, roundFrame(outSeconds * fps)));
    right.incoming = Math.min(right.end - right.start, Math.max(1, roundFrame(inSeconds * fps)));
  }

  for (const span of spans) {
    const available = span.end - span.start;
    const requested = span.incoming + span.outgoing;
    if (requested <= available) continue;
    span.incoming = available === 1 ? 1 : Math.max(1, Math.min(
      available - 1, roundFrame(available * span.incoming / requested),
    ));
    span.outgoing = available - span.incoming;
  }

  return spans.flatMap((left, index) => {
    const right = spans[index + 1];
    if (!left.picture || !right?.picture || !left.outgoing || !right.incoming) return [];
    return [{
      left: left.picture,
      right: right.picture,
      start: left.end - left.outgoing,
      cut: left.end,
      end: left.end + right.incoming,
    }];
  });
}

export function sampleTimelineDissolve(plan: TimelineDissolve, frame: number, fps: number) {
  const active = frame >= plan.start && frame < plan.end;
  const at = Math.max(plan.start, Math.min(plan.end - 1, frame));
  const position = (at - plan.start) / (plan.end - plan.start);
  const sample = (picture: PictureClip, sourceFrame: number, moving: boolean): DissolveSample => ({
    clip: picture.clip,
    sourceTime: picture.trimIn + (sourceFrame - picture.start) / fps * picture.speed,
    speed: picture.speed,
    moving,
  });
  return {
    active,
    mix: position * position * (3 - 2 * position),
    left: sample(plan.left, Math.min(at, plan.cut - 1), active && at < plan.cut - 1),
    right: sample(plan.right, Math.max(at, plan.cut), active && at >= plan.cut),
  };
}
