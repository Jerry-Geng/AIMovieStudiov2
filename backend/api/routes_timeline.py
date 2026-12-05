"""
Timeline Routes - Save/load timeline state per project.

The timeline is the final assembly point where video clips, audio,
and images are arranged into a sequence.
"""

import asyncio
import json
import logging
import math
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Optional, List
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from core.logic.job_ledger import upsert_job
from api.routes_subtitles import normalize_subtitle_style
from api.routes_delivery_presets import resolve_delivery_preset

router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"
RENDER_STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "timeline_renders"
_ACTIVE_RENDER_STATUSES = {"pending", "processing"}
_RENDER_PRESETS = {"source", "720p", "1080p", "4k"}
_render_tasks: dict[str, asyncio.Task] = {}
logger = logging.getLogger(__name__)


def _timeline_path(project_id: str) -> Path:
    return VAULT_DIR / project_id / "timeline.json"


@router.get("/{project_id}")
async def get_timeline(project_id: str):
    """Get the timeline state for a project."""
    tl_path = _timeline_path(project_id)
    if tl_path.exists():
        with open(tl_path, "r") as f:
            return json.load(f)
    return {
        "projectId": project_id,
        "fps": 24,
        "format": {"aspectRatio": "16:9", "width": 1920, "height": 1080},
        "videoTracks": [],
        "audioTracks": [],
        "subtitleTracks": [],
        "subtitleStyle": normalize_subtitle_style(None),
    }


@router.put("/{project_id}")
async def save_timeline(project_id: str, timeline: dict):
    """Save the timeline state for a project."""
    tl_path = _timeline_path(project_id)
    tl_path.parent.mkdir(parents=True, exist_ok=True)
    with open(tl_path, "w") as f:
        json.dump(timeline, f, indent=2)
    return timeline


@router.post("/{project_id}")
async def save_timeline_post(project_id: str, timeline: dict):
    """Save the timeline state for a project (POST alias for compatibility)."""
    return await save_timeline(project_id, timeline)


# =============================================================================
# Render Timeline to MP4
# =============================================================================

def _resolve_source_url(source_url: str) -> Optional[Path]:
    """Resolve a clip sourceUrl to a local file path."""
    if not source_url:
        return None
    # Remove query params
    clean = source_url.split("?")[0]
    # Strip protocol+host if present (e.g. http://localhost:3000/assets/...)
    if "://" in clean:
        from urllib.parse import urlparse
        parsed = urlparse(clean)
        clean = parsed.path
    # If it starts with /assets/, map to VAULT_DIR
    if clean.startswith("/assets/"):
        rel = clean[len("/assets/"):]
        path = VAULT_DIR / rel
        if path.exists():
            return path
    # If it starts with /api/assets/, strip /api
    if clean.startswith("/api/assets/"):
        rel = clean[len("/api/assets/"):]
        path = VAULT_DIR / rel
        if path.exists():
            return path
    # Try as absolute path
    p = Path(clean)
    if p.exists():
        return p
    return None


_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".svg", ".ico"}


def _is_image_clip(clip: dict) -> bool:
    """Check if a clip references an image file rather than a video."""
    if clip.get("sourceType") == "asset_image":
        return True
    url = (clip.get("sourceUrl") or "").split("?")[0].lower()
    return any(url.endswith(ext) for ext in _IMAGE_EXTENSIONS)


def _nonnegative_seconds(value, default: float = 0.0) -> float:
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return float(value)
    return default


def _volume_gain(value) -> float:
    if type(value) in (int, float) and math.isfinite(value):
        return max(0.0, min(1.0, float(value)))
    return 1.0


def _get_clip_duration(clip: dict) -> float:
    trim_in = _nonnegative_seconds(clip.get("trimInSeconds"))
    trim_out = _nonnegative_seconds(clip.get("trimOutSeconds"))
    if trim_out > trim_in:
        return trim_out - trim_in
    return _nonnegative_seconds(clip.get("mediaDurationSeconds")) or 5.0


@dataclass(frozen=True)
class _Transition:
    kind: str
    seconds: float

    @classmethod
    def from_clip(cls, value):
        if not isinstance(value, dict):
            return None
        kind = value.get("type")
        seconds = _nonnegative_seconds(value.get("durationSeconds"))
        if kind in ("fade_black", "fade_white", "wipe_left", "wipe_right", "dissolve") and seconds:
            return cls(kind, seconds)
        return None


@dataclass(frozen=True)
class _PictureClip:
    path: Path
    start: int
    end: int
    trim_in: float
    speed: float
    is_image: bool
    transition_in: Optional[_Transition]
    transition_out: Optional[_Transition]


def _picture_spans(clips: list[_PictureClip], end_frame: int):
    """Yield visible spans in timeline order, with the first clip taking priority."""
    boundaries = sorted({0, end_frame} | {frame for clip in clips for frame in (clip.start, clip.end)})
    previous = None
    for start, end in zip(boundaries, boundaries[1:]):
        clip = next((item for item in clips if item.start <= start < item.end), None)
        if previous is not None and previous[0] is clip:
            previous = (clip, previous[1], end)
        else:
            if previous is not None:
                yield previous
            previous = (clip, start, end)
    if previous is not None:
        yield previous


def _apply_picture_transitions(
    filters: list[str], stream: str, clip: _PictureClip, start: int, end: int,
    width: int, height: int, fps: int, span_index: int,
) -> str:
    """Add clip-edge mattes, measured from the original clip rather than the visible span."""
    edges = []
    if (
        clip.transition_in and clip.transition_in.kind != "dissolve"
        and (start - clip.start) / fps < clip.transition_in.seconds
    ):
        edges.append((clip.transition_in, f"t+{(start - clip.start) / fps}"))
    # The final frame is sampled one frame interval before the span ends.
    if (
        clip.transition_out and clip.transition_out.kind != "dissolve"
        and (clip.end - end + 1) / fps < clip.transition_out.seconds
    ):
        edges.append((clip.transition_out, f"{(clip.end - start) / fps}-t"))

    # The preview checks fades before wipes, and checks the in edge first for each type.
    edges.sort(key=lambda edge: edge[0].kind.startswith("wipe_"))
    previous_edges = []
    nframes = end - start
    for index, (transition, distance) in enumerate(edges):
        progress = f"clip(({distance.upper()})/{transition.seconds},0,1)"
        condition = f"lt(({distance}),{transition.seconds})"
        enabled = "*".join([condition, *(f"not({other})" for other in previous_edges)])
        previous_edges.append(condition)

        color = "white" if transition.kind == "fade_white" else "black"
        if transition.kind == "wipe_left":
            expr = f"if(lt(X,W*(1-{progress})),B,A)"
        elif transition.kind == "wipe_right":
            expr = f"if(gte(X,W*{progress}),B,A)"
        else:
            expr = f"A*{progress}+B*(1-{progress})"

        matte = f"[matte{span_index}_{index}]"
        output = f"[transition{span_index}_{index}]"
        filters.append(
            f"color=c={color}:s={width}x{height}:r={fps},format=yuv420p,trim=end_frame={nframes}{matte}"
        )
        filters.append(
            f"{stream}{matte}blend=all_expr='{expr}':shortest=1:enable='{enabled}'{output}"
        )
        stream = output
    return stream


def _dissolve_frames(spans, fps: int) -> tuple[list[int], list[int]]:
    """Reserve frames on both sides of paired transitions without moving the cut."""
    incoming = [0] * len(spans)
    outgoing = [0] * len(spans)
    for index, ((left, left_start, cut), (right, right_start, right_end)) in enumerate(zip(spans, spans[1:])):
        if (
            left is None or right is None or left.end != cut or right.start != cut or right_start != cut
            or left.transition_out is None or left.transition_out.kind != "dissolve"
            or right.transition_in is None or right.transition_in.kind != "dissolve"
        ):
            continue
        outgoing[index] = min(cut - left_start, max(1, round(left.transition_out.seconds * fps)))
        incoming[index + 1] = min(right_end - cut, max(1, round(right.transition_in.seconds * fps)))

    for index, (_, start, end) in enumerate(spans):
        available = end - start
        requested = incoming[index] + outgoing[index]
        if requested > available:
            if available == 1:
                # A one-frame clip can only contribute to one side.
                incoming[index], outgoing[index] = 1, 0
            else:
                incoming[index] = max(1, min(available - 1, round(available * incoming[index] / requested)))
                outgoing[index] = available - incoming[index]

    # A dissolve requires both sides. Release a reservation whose partner was dropped.
    for index in range(len(spans) - 1):
        if not outgoing[index] or not incoming[index + 1]:
            outgoing[index] = incoming[index + 1] = 0
    return incoming, outgoing


def _picture_input(
    inputs: list[list[str]], filters: list[str], clip: _PictureClip,
    start: int, end: int, label: str, width: int, height: int, fps: int,
    *, hold_first: int = 0, hold_last: int = 0,
) -> None:
    picture_frames = end - start
    seconds = picture_frames / fps
    if clip.is_image:
        args = ["-framerate", str(fps), "-loop", "1", "-t", str(seconds), "-i", str(clip.path)]
        speed = 1.0
    else:
        trim_in = clip.trim_in + (start - clip.start) / fps * clip.speed
        args = ["-ss", str(trim_in), "-t", str(seconds * clip.speed), "-i", str(clip.path)]
        speed = clip.speed
    input_index = len(inputs)
    inputs.append(args)
    filters.append(
        f"[{input_index}:v:0]setpts=(PTS-STARTPTS)/{speed},fps={fps},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
        f"tpad=stop_mode=clone:stop={picture_frames},trim=end_frame={picture_frames},"
        f"tpad=start_mode=clone:start={hold_first}:stop_mode=clone:stop={hold_last},"
        f"setpts=PTS-STARTPTS{label}"
    )


def _has_no_audio_stream(path: Path) -> bool:
    """Only skip audio if ffprobe confirms that the media has no audio stream."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True, check=False, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and not result.stdout.strip()


def _ass_time(seconds: float) -> str:
    """Format seconds as the centisecond time used by ASS subtitles."""
    total = max(0, round(float(seconds) * 100))
    hours, remainder = divmod(total, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    secs, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"


def _ass_escape(value: str) -> str:
    return (
        str(value)
        .replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", r"\N")
    )


def _ass_color(value: object, opacity: object = 1.0, fallback: str = "#FFFFFF") -> str:
    color = str(value or fallback).strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = fallback
    try:
        visible = min(1.0, max(0.0, float(opacity)))
    except (TypeError, ValueError):
        visible = 1.0
    alpha = round((1.0 - visible) * 255)
    red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
    return f"&H{alpha:02X}{blue:02X}{green:02X}{red:02X}"


def _subtitle_ass_file(
    subtitle_tracks: object,
    output_dir: Path,
    job_id: str,
    subtitle_style: object = None,
) -> Path | None:
    """Write enabled timeline subtitle tracks and the shared style to ASS."""
    if not isinstance(subtitle_tracks, list):
        return None
    style = normalize_subtitle_style(subtitle_style)
    dialogues: list[tuple[float, float, str]] = []
    for track in subtitle_tracks:
        if not isinstance(track, dict) or track.get("enabled") is False:
            continue
        cues = track.get("cues", [])
        if not isinstance(cues, list):
            continue
        for cue in cues:
            if not isinstance(cue, dict):
                continue
            try:
                offset = float(style.get("offsetSeconds", 0))
                raw_start = float(cue.get("startTime", 0)) + offset
                raw_end = float(cue.get("endTime", float(cue.get("startTime", 0)) + 1)) + offset
                start = max(0.0, raw_start)
                end = max(start + 0.01, raw_end)
            except (TypeError, ValueError):
                continue
            text = str(cue.get("text") or "").strip()
            if not text:
                continue
            speaker = str(cue.get("speaker") or "").strip()
            if speaker:
                text = f"{speaker}: {text}"
            dialogues.append((start, end, _ass_escape(text)))
    if not dialogues:
        return None

    dialogues.sort(key=lambda item: (item[0], item[1]))
    font_name = str(style.get("fontFamily") or os.getenv("SUBTITLE_FONT_NAME", "DejaVu Sans")).strip() or "DejaVu Sans"
    try:
        font_size = float(style.get("fontSize", os.getenv("SUBTITLE_FONT_SIZE", "48")))
    except (TypeError, ValueError):
        font_size = 48
    try:
        margin_percent = float(style.get("marginPercent", 5))
        outline_width = float(style.get("outlineWidth", 3))
        shadow_x = float(style.get("shadowX", 1))
        shadow_y = float(style.get("shadowY", 1))
    except (TypeError, ValueError):
        margin_percent, outline_width, shadow_x, shadow_y = 5, 3, 1, 1
    margin_x = max(0, round(1920 * margin_percent / 100))
    margin_y = max(0, round(1080 * margin_percent / 100))
    position = str(style.get("position") or "bottom")
    alignment = {"top": 8, "center": 5, "bottom": 2}.get(position, 2)
    shadow = max(abs(shadow_x), abs(shadow_y))
    primary_colour = _ass_color(style.get("color"), 1, "#FFFFFF")
    outline_colour = _ass_color(style.get("outlineColor"), 1, "#000000")
    back_colour = _ass_color(style.get("backgroundColor"), style.get("backgroundOpacity"), "#000000")
    shadow_colour = _ass_color(style.get("shadowColor"), style.get("shadowOpacity"), "#000000")
    has_background = float(style.get("backgroundOpacity", 0) or 0) > 0.001
    ass = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Box,{_ass_escape(font_name)},{font_size:g},&HFF000000,&HFF000000,&HFF000000,{back_colour},0,0,0,0,100,100,0,0,3,0,0,{alignment},{margin_x},{margin_x},{margin_y},1",
        f"Style: Default,{_ass_escape(font_name)},{font_size:g},{primary_colour},{primary_colour},{outline_colour},{shadow_colour},0,0,0,0,100,100,0,0,1,{outline_width:g},{shadow:g},{alignment},{margin_x},{margin_x},{margin_y},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for start, end, text in dialogues:
        if has_background:
            ass.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Box,,0,0,0,,{text}")
        ass.append(f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{text}")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=output_dir, prefix=f".{job_id}-subtitles-", suffix=".ass", delete=False,
    ) as file:
        file.write("\n".join(ass) + "\n")
        return Path(file.name)


def _ffmpeg_filter_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")


def _build_ffmpeg_command(
    clips: List[dict],
    audio_clips: List[dict],
    output_path: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    subtitle_file: str | None = None,
    subtitle_font_file: str | None = None,
    output_settings: Optional[dict] = None,
) -> List[str]:
    """Export the timeline's placement, gaps, trim points and video speed."""
    cmd = ["ffmpeg", "-y"]
    inputs = []
    filters = []
    picture_clips = []
    video_end = 0
    # Legacy video clips without a start time are still appended in sequence.
    for clip in clips:
        path = _resolve_source_url(clip.get("sourceUrl", ""))
        if not path:
            print(f"[render] WARNING: could not resolve sourceUrl: {clip.get('sourceUrl', '')}")
            continue
        speed = _nonnegative_seconds(clip.get("speed"), 1.0) or 1.0
        start_seconds = _nonnegative_seconds(clip.get("startTime"), video_end / fps)
        start = round(start_seconds * fps)
        end = max(start + 1, round((start_seconds + _get_clip_duration(clip) / speed) * fps))
        picture_clips.append(_PictureClip(
            path, start, end, _nonnegative_seconds(clip.get("trimInSeconds")), speed, _is_image_clip(clip),
            _Transition.from_clip(clip.get("transitionIn")),
            _Transition.from_clip(clip.get("transitionOut")),
        ))
        video_end = max(video_end, end)

    audio_end = 0.0
    audio_labels = []
    silent_shots: dict[Path, bool] = {}
    for clip in audio_clips:
        path = _resolve_source_url(clip.get("sourceUrl", ""))
        if not path:
            print(f"[render] WARNING: could not resolve audio sourceUrl: {clip.get('sourceUrl', '')}")
            continue
        if clip.get("sourceType") == "shot":
            if path not in silent_shots:
                silent_shots[path] = _has_no_audio_stream(path)
            if silent_shots[path]:
                continue
        duration = _get_clip_duration(clip)
        trim_in = _nonnegative_seconds(clip.get("trimInSeconds"))
        start = _nonnegative_seconds(clip.get("startTime"))
        input_index = len(inputs)
        inputs.append(["-ss", str(trim_in), "-t", str(duration), "-i", str(path)])
        label = f"[a{len(audio_labels)}]"
        chain = [
            "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
            "asetpts=PTS-STARTPTS",
        ]
        gain = _volume_gain(clip.get("volume")) * _volume_gain(clip.get("_track_volume"))
        if gain != 1:
            chain.append(f"volume={gain}")
        fade_in = min(duration, _nonnegative_seconds(clip.get("fadeInSeconds")))
        fade_out = min(duration, _nonnegative_seconds(clip.get("fadeOutSeconds")))
        if fade_in:
            chain.append(f"afade=t=in:st=0:d={fade_in}")
        if fade_out:
            chain.append(f"afade=t=out:st={duration - fade_out}:d={fade_out}")
        # Apply clip-relative edits before delaying the clip to its timeline position.
        delay = round(start * 48000)
        chain.append(f"adelay={delay}S:all=1")
        filters.append(f"[{input_index}:a:0]{','.join(chain)}{label}")
        audio_end = max(audio_end, start + duration)
        audio_labels.append(label)

    video_labels = []
    if picture_clips:
        end_frame = max(video_end, math.ceil(audio_end * fps))
        spans = list(_picture_spans(picture_clips, end_frame))
        incoming, outgoing = _dissolve_frames(spans, fps)
        for index, (clip, start, end) in enumerate(spans):
            solo_start = start + incoming[index]
            solo_end = end - outgoing[index]
            if solo_start < solo_end:
                label = f"[picture{index}]"
                if clip is None:
                    filters.append(
                        f"color=c=black:s={width}x{height}:r={fps},"
                        f"trim=end_frame={solo_end - solo_start},setsar=1{label}"
                    )
                else:
                    _picture_input(inputs, filters, clip, solo_start, solo_end, label, width, height, fps)
                    label = _apply_picture_transitions(
                        filters, label, clip, solo_start, solo_end, width, height, fps, index,
                    )
                video_labels.append(label)

            before = outgoing[index]
            if before:
                next_clip, cut, _ = spans[index + 1]
                after = incoming[index + 1]
                left = f"[dissolve_left{index}]"
                right = f"[dissolve_right{index}]"
                output = f"[dissolve{index}]"
                # Hold the boundary frames on the opposite side of the cut. This
                # keeps the next clip's trim point and audio timing intact.
                _picture_input(inputs, filters, clip, end - before, end, left, width, height, fps, hold_last=after)
                _picture_input(inputs, filters, next_clip, cut, cut + after, right, width, height, fps, hold_first=before)
                progress = f"clip(T/{(before + after) / fps},0,1)"
                mix = f"st(0,{progress});st(1,ld(0)*ld(0)*(3-2*ld(0)));A*(1-ld(1))+B*ld(1)"
                filters.append(f"{left}{right}blend=all_expr='{mix}':shortest=1{output}")
                video_labels.append(output)
        filters.append(f"{''.join(video_labels)}concat=n={len(video_labels)}:v=1:a=0[vout]")

    if not video_labels and not audio_labels:
        return []
    if audio_labels:
        filters.append(
            f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=longest:normalize=0[aout]"
        )

    for input_args in inputs:
        cmd.extend(input_args)
    cmd.extend(["-filter_complex", ";".join(filters)])
    if video_labels:
        video_output_label = "[vout]"
        if subtitle_file:
            font_file = Path(subtitle_font_file or os.getenv("SUBTITLE_FONT_FILE", "")).expanduser()
            subtitle_filter = f"[vout]subtitles=filename='{_ffmpeg_filter_path(Path(subtitle_file))}'"
            if font_file.is_file():
                subtitle_filter += f":fontsdir='{_ffmpeg_filter_path(font_file.parent)}'"
            subtitle_filter += ":charenc=UTF-8[vsub]"
            filters.append(subtitle_filter)
            # The filter graph is already serialized above, so rebuild it with
            # the subtitle filter included before the final output mappings.
            cmd[cmd.index("-filter_complex") + 1] = ";".join(filters)
            video_output_label = "[vsub]"
        cmd.extend(["-map", video_output_label])
    if audio_labels:
        cmd.extend(["-map", "[aout]"])
    settings = output_settings or {}
    container = str(settings.get("container") or "mp4")
    video_codec = str(settings.get("video_codec") or "libx264")
    video_preset = str(settings.get("video_preset") or "medium")
    crf = int(settings.get("crf", 18))
    video_bitrate = settings.get("video_bitrate")
    audio_codec = str(settings.get("audio_codec") or "aac")
    audio_bitrate = str(settings.get("audio_bitrate") or "192k")
    audio_sample_rate = int(settings.get("audio_sample_rate", 48000))
    audio_channels = int(settings.get("audio_channels", 2))
    pixel_format = str(settings.get("pixel_format") or "yuv420p")
    if video_labels:
        cmd.extend(["-c:v", video_codec])
        if not video_codec.startswith("libvpx"):
            cmd.extend(["-preset", video_preset])
        if video_bitrate:
            cmd.extend(["-b:v", str(video_bitrate)])
        else:
            cmd.extend(["-crf", str(crf)])
        cmd.extend(["-pix_fmt", pixel_format])
    if audio_labels:
        cmd.extend(["-c:a", audio_codec, "-b:a", audio_bitrate, "-ar", str(audio_sample_rate), "-ac", str(audio_channels)])
    if container in {"mp4", "mov"}:
        cmd.extend(["-movflags", "+faststart"])
    cmd.extend(["-f", container, output_path])
    return cmd


def _render_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_render_project_id(project_id: str):
    if (
        not project_id or project_id in {".", ".."} or len(project_id) > 128
        or any(char in project_id for char in ("/", "\\", "\0"))
    ):
        raise HTTPException(status_code=400, detail="Invalid project id")


def _render_job_path(project_id: str, job_id: str) -> Path:
    return RENDER_STATE_DIR / project_id / f"{job_id}.json"


def _read_render_job(path: Path) -> Optional[dict]:
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(job, dict)
            or job.get("project_id") != path.parent.name
            or job.get("job_id") != path.stem
            or not re.fullmatch(r"render_[0-9a-f]{12}", path.stem)
            or not isinstance(job.get("created_at"), str)
            or job.get("status") not in ("pending", "processing", "completed", "failed")
        ):
            raise ValueError("Invalid render checkpoint")
        return job
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        logger.warning("Unable to read timeline render checkpoint %s", path, exc_info=True)
        return None


def _save_render_job(job: dict):
    path = _render_job_path(job["project_id"], job["job_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
        ) as f:
            temp_path = Path(f.name)
            json.dump(job, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    upsert_job(
        "timeline_render",
        job["job_id"],
        project_id=job["project_id"],
        status=job["status"],
        request_snapshot={
            "timeline": job.get("timeline"),
            "delivery_preset": job.get("delivery_preset"),
        },
        state=job,
        result_snapshot=_public_render_job(job),
        error=job.get("error_message"),
    )


def _public_render_job(job: dict) -> dict:
    return {key: value for key, value in job.items() if key != "timeline"}


def _latest_render_job(project_id: str) -> Optional[dict]:
    jobs = (
        _read_render_job(path)
        for path in (RENDER_STATE_DIR / project_id).glob("render_*.json")
    )
    return max(
        (job for job in jobs if job is not None),
        key=lambda job: (job["status"] in _ACTIVE_RENDER_STATUSES, job["created_at"]),
        default=None,
    )


async def _encode_mp4(cmd: list[str]):
    process = await asyncio.create_subprocess_exec(
        *cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    output = asyncio.create_task(process.communicate())
    try:
        _, stderr = await asyncio.wait_for(asyncio.shield(output), timeout=600)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await output
    if process.returncode:
        message = stderr.decode(errors="replace").strip()[-2000:]
        raise RuntimeError(message or f"FFmpeg exited with code {process.returncode}")


async def _run_render_job(job: dict):
    job_id = job["job_id"]
    project_id = job["project_id"]
    preset = job.get("preset", "source")
    timeline = job.get("timeline") or {}
    delivery_preset = job.get("delivery_preset")
    output_dir = VAULT_DIR / project_id / "renders"
    output_path = output_dir / f"render_{job_id}.mp4"
    partial_path = None
    subtitle_path: Path | None = None
    job.update(status="processing", updated_at=_render_timestamp())
    _save_render_job(job)

    try:
        delivery_preset = delivery_preset or resolve_delivery_preset(project_id, preset, timeline, VAULT_DIR)
        if not delivery_preset:
            raise ValueError(f"Unknown delivery preset: {preset}")
        extension = {"mp4": "mp4", "mov": "mov", "webm": "webm"}.get(delivery_preset.get("container"), "mp4")
        output_path = output_dir / f"render_{job_id}.{extension}"
        project_dir = output_dir.parent
        if project_dir.resolve().parent != VAULT_DIR.resolve() or not project_dir.is_dir():
            raise ValueError("Project no longer exists")

        # Publication is atomic. If the process stopped after publishing the file,
        # finish its checkpoint without rendering again.
        if not output_path.is_file():
            timeline = job["timeline"]
            video_clips = [clip for track in timeline.get("videoTracks", []) for clip in track.get("clips", [])]
            audio_clips = [
                {**clip, "_track_volume": 0 if track.get("muted") is True else track.get("volume")}
                for track in timeline.get("audioTracks", [])
                for clip in track.get("clips", [])
            ]
            width = int(delivery_preset.get("width") or (timeline.get("format") or {}).get("width", 1920))
            height = int(delivery_preset.get("height") or (timeline.get("format") or {}).get("height", 1080))
            fps = int(delivery_preset.get("fps") or timeline.get("fps", 24))

            output_dir.mkdir(exist_ok=True)
            for stale in output_dir.glob(f".{job_id}-*.partial"):
                stale.unlink(missing_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=output_dir, prefix=f".{job_id}-", suffix=".partial", delete=False,
            ) as f:
                partial_path = Path(f.name)

            subtitle_style = normalize_subtitle_style(timeline.get("subtitleStyle"))
            if delivery_preset.get("subtitle_mode", "burn_in") == "none":
                subtitle_path = None
            else:
                subtitle_path = _subtitle_ass_file(
                    timeline.get("subtitleTracks"),
                    output_dir,
                    job_id,
                    subtitle_style,
                )

            cmd = await asyncio.to_thread(
                _build_ffmpeg_command,
                video_clips,
                audio_clips,
                str(partial_path),
                width,
                height,
                fps,
                str(subtitle_path) if subtitle_path else None,
                str(subtitle_style.get("fontFile") or "") or None,
                delivery_preset,
            )
            if not cmd:
                raise ValueError("No valid video or audio clips found in timeline. Check that clip sourceUrl paths resolve to local files.")
            cmd[1:1] = ["-nostdin", "-loglevel", "error"]
            await _encode_mp4(cmd)
            if not partial_path.stat().st_size:
                raise RuntimeError("FFmpeg produced an empty file")
            partial_path.replace(output_path)

        job.update(
            status="completed",
            video_url=f"/assets/{project_id}/renders/{output_path.name}",
            file_size=output_path.stat().st_size,
        )
    except Exception as exc:
        logger.exception("Timeline render %s failed", job_id)
        message = "FFmpeg timed out after 10 minutes" if isinstance(exc, asyncio.TimeoutError) else str(exc)
        job.update(status="failed", error_message=message)
    finally:
        if partial_path is not None:
            partial_path.unlink(missing_ok=True)
        if subtitle_path is not None:
            subtitle_path.unlink(missing_ok=True)

    job.pop("timeline", None)
    job["updated_at"] = _render_timestamp()
    _save_render_job(job)


def _schedule_render_job(job: dict):
    job_id = job["job_id"]
    if job_id in _render_tasks:
        return
    task = asyncio.create_task(_run_render_job(job))
    _render_tasks[job_id] = task

    def finished(task: asyncio.Task):
        _render_tasks.pop(job_id, None)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Could not process timeline render %s", job_id, exc_info=task.exception())

    task.add_done_callback(finished)


async def resume_saved_timeline_renders():
    for path in RENDER_STATE_DIR.glob("*/render_*.json"):
        job = _read_render_job(path)
        if job and job["status"] in _ACTIVE_RENDER_STATUSES:
            _schedule_render_job(job)


async def shutdown_timeline_renders():
    tasks = list(_render_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@router.post("/{project_id}/render")
async def render_timeline(project_id: str, preset: str = "source", timeline: Optional[dict] = None):
    """Save the submitted timeline snapshot and start a background render."""
    _check_render_project_id(project_id)
    if preset not in _RENDER_PRESETS:
        raise HTTPException(status_code=422, detail="Unknown render preset")

    project_dir = VAULT_DIR / project_id
    if project_dir.resolve().parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    current = _latest_render_job(project_id)
    if current and current["status"] in _ACTIVE_RENDER_STATUSES:
        _schedule_render_job(current)
        return _public_render_job(current)

    # Legacy clients still export the most recently saved timeline.
    if timeline is None:
        tl_path = _timeline_path(project_id)
        if not tl_path.exists():
            raise HTTPException(status_code=404, detail="No timeline found. Save the timeline first.")
        timeline = json.loads(tl_path.read_text(encoding="utf-8"))
    video_tracks = timeline.get("videoTracks", [])
    if not isinstance(video_tracks, list) or any(not isinstance(track, dict) for track in video_tracks):
        raise HTTPException(status_code=422, detail="Invalid timeline video tracks")
    if not any(track.get("clips") for track in video_tracks):
        raise HTTPException(status_code=400, detail="Timeline has no video clips to render")

    delivery_preset = resolve_delivery_preset(project_id, preset, timeline, VAULT_DIR)
    if not delivery_preset:
        raise HTTPException(status_code=422, detail="Unknown delivery preset")

    now = _render_timestamp()
    job = {
        "job_id": f"render_{uuid.uuid4().hex[:12]}",
        "project_id": project_id,
        "status": "pending",
        "video_url": None,
        "error_message": None,
        "created_at": now,
        "updated_at": now,
        "preset": preset,
        "delivery_preset": delivery_preset,
        "timeline": timeline,
    }
    _save_render_job(job)
    _schedule_render_job(job)
    return _public_render_job(job)


@router.get("/{project_id}/render")
async def get_latest_render(project_id: str):
    """Return the active or most recent render so editors can reconnect."""
    _check_render_project_id(project_id)
    job = _latest_render_job(project_id)
    return _public_render_job(job) if job else None


@router.get("/{project_id}/render/{job_id}")
async def get_render_status(project_id: str, job_id: str):
    """Check the status of a timeline render job."""
    _check_render_project_id(project_id)
    if not re.fullmatch(r"render_[0-9a-f]{12}", job_id):
        raise HTTPException(status_code=404, detail="Render job not found")
    job = _read_render_job(_render_job_path(project_id, job_id))
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found")
    return _public_render_job(job)


@router.get("/{project_id}/renders")
async def list_renders(project_id: str):
    """List all completed renders for a project."""
    _check_render_project_id(project_id)
    render_dir = VAULT_DIR / project_id / "renders"
    if not render_dir.exists():
        return {"project_id": project_id, "renders": []}

    renders = []
    for p in sorted(render_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".webm"}:
            renders.append({
                "filename": p.name,
                "video_url": f"/assets/{project_id}/renders/{p.name}",
                "size_bytes": p.stat().st_size,
                "modified_at": datetime.utcfromtimestamp(p.stat().st_mtime).isoformat(),
            })
    return {"project_id": project_id, "renders": renders}
