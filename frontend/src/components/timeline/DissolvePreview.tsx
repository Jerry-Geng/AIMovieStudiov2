import { useCallback, useEffect, useRef, useState } from "react";
import { isTimelinePictureStill, sampleTimelineDissolve } from "@/lib/timelineDissolve";
import type { TimelineDissolve } from "@/lib/timelineDissolve";

type PictureSample = ReturnType<typeof sampleTimelineDissolve>["left"];

function DissolveLayer({
  sample, opacity, advancing, setReady,
}: {
  sample: PictureSample;
  opacity: number;
  advancing: boolean;
  setReady: (ready: boolean) => void;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const moving = advancing && sample.moving;
  const syncVideo = useCallback(() => {
    const video = videoRef.current;
    if (!video || video.readyState < 1) return;
    if (!moving) video.pause();
    if (video.seeking) return;

    const target = Number.isFinite(video.duration)
      ? Math.min(sample.sourceTime, Math.max(0, video.duration - 0.001))
      : sample.sourceTime;
    const tolerance = moving && !video.paused ? Math.min(0.12, 0.05 * sample.speed) : 0.004;
    if (Math.abs(video.currentTime - target) > tolerance) {
      video.currentTime = target;
      return;
    }
    if (video.readyState < 2) return;
    setReady(true);
    if (moving && video.paused && !video.ended) {
      video.playbackRate = sample.speed;
      void video.play().catch(() => {});
    }
  }, [moving, sample.sourceTime, sample.speed, setReady]);

  useEffect(() => {
    syncVideo();
  }, [syncVideo]);
  useEffect(() => {
    const video = videoRef.current;
    return () => video?.pause();
  }, []);

  const style = { opacity };
  const className = "absolute inset-0 h-full w-full bg-black object-contain";
  if (isTimelinePictureStill(sample.clip)) {
    return <img
      src={sample.clip.sourceUrl}
      alt=""
      className={className}
      style={style}
      onLoad={() => setReady(true)}
      onError={() => setReady(false)}
    />;
  }
  return <video
    ref={videoRef}
    src={sample.clip.sourceUrl}
    className={className}
    style={style}
    preload="auto"
    muted
    playsInline
    onLoadedMetadata={syncVideo}
    onLoadedData={syncVideo}
    onSeeked={syncVideo}
    onError={() => setReady(false)}
  />;
}

export function DissolvePreview({
  plan, frame, fps, playing,
}: {
  plan: TimelineDissolve;
  frame: number;
  fps: number;
  playing: boolean;
}) {
  const [leftReady, setLeftReady] = useState(false);
  const [rightReady, setRightReady] = useState(false);
  const sample = sampleTimelineDissolve(plan, frame, fps);
  return (
    <div
      className="pointer-events-none absolute inset-0"
      aria-hidden="true"
      style={{ opacity: sample.active && leftReady && rightReady ? 1 : 0 }}
    >
      {/* An opaque left layer and a translucent right layer produce a linear blend. */}
      <DissolveLayer sample={sample.left} opacity={1} advancing={playing} setReady={setLeftReady} />
      <DissolveLayer sample={sample.right} opacity={sample.mix} advancing={playing} setReady={setRightReady} />
    </div>
  );
}
