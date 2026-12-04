import type { TimelineClip, TimelineTrack } from "./api";

function nonnegative(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

function unitVolume(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.max(0, Math.min(1, value))
    : 1;
}

export function getTimelineAudioTiming(clip: TimelineClip) {
  const trimIn = nonnegative(clip.trimInSeconds);
  const trimOut = nonnegative(clip.trimOutSeconds);
  const start = nonnegative(clip.startTime);
  const duration = trimOut > trimIn ? trimOut - trimIn : nonnegative(clip.mediaDurationSeconds) || 5;
  return { trimIn, start, duration, end: start + duration };
}

export function getTimelinePlaybackTracks(tracks: TimelineTrack[], soloIds: string[]): TimelineTrack[] {
  const solo = new Set(soloIds);
  if (!tracks.some((track) => solo.has(track.id))) return tracks;
  return tracks.map((track) => solo.has(track.id) ? track : { ...track, muted: true });
}

export function hasLinkedTimelineAudio(video: TimelineClip, tracks: TimelineTrack[]): boolean {
  return tracks.some((track) => track.clips.some((audio) =>
    audio.sourceUrl && (video.groupId
      ? audio.groupId === video.groupId
      : audio.sourceType === "shot" && audio.sourceUrl === video.sourceUrl)
  ));
}

function audioGain(clip: TimelineClip, track: TimelineTrack, elapsed: number, duration: number): number {
  const fadeIn = Math.min(duration, nonnegative(clip.fadeInSeconds));
  const fadeOut = Math.min(duration, nonnegative(clip.fadeOutSeconds));
  const fadeInGain = fadeIn ? Math.min(1, elapsed / fadeIn) : 1;
  const fadeOutGain = fadeOut ? Math.min(1, (duration - elapsed) / fadeOut) : 1;
  return unitVolume(track.volume) * unitVolume(clip.volume) * fadeInGain * fadeOutGain;
}

function releaseAudio(audio: HTMLAudioElement) {
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
}

export function stopTimelineAudio(active: Map<string, HTMLAudioElement>) {
  for (const audio of active.values()) releaseAudio(audio);
  active.clear();
}

export function syncTimelineAudio(
  active: Map<string, HTMLAudioElement>,
  tracks: TimelineTrack[],
  time: number,
) {
  const playing = new Set<string>();
  for (const track of tracks) {
    if (track.muted) continue;
    for (const clip of track.clips) {
      const { start, end, duration, trimIn } = getTimelineAudioTiming(clip);
      if (time < start || time >= end || !clip.sourceUrl) continue;

      const key = JSON.stringify([track.id, clip.id]);
      playing.add(key);
      const targetTime = trimIn + time - start;
      const volume = audioGain(clip, track, time - start, duration);
      const existing = active.get(key);
      if (existing?.getAttribute("src") === clip.sourceUrl) {
        existing.volume = volume;
        if (existing.readyState >= 1 && !existing.seeking && !existing.ended
          && Math.abs(existing.currentTime - targetTime) > 0.15) {
          existing.currentTime = targetTime;
        }
        continue;
      }

      if (existing) releaseAudio(existing);
      const audio = new Audio();
      audio.src = clip.sourceUrl;
      audio.volume = volume;
      audio.currentTime = targetTime;
      active.set(key, audio);
      void audio.play().catch(() => {
        // Some imported videos contain no audio stream, or playback may be blocked.
      });
    }
  }

  for (const [key, audio] of active) {
    if (!playing.has(key)) {
      releaseAudio(audio);
      active.delete(key);
    }
  }
}
