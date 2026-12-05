"""Subtitle tracks, SRT/VTT interchange, timing correction and transcription."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_PROJECT_LOCKS: dict[str, asyncio.Lock] = {}
_TIMELINE_SCHEMA_VERSION = 1
_SUBTITLE_TEMPLATES = {"classic", "minimal", "boxed", "cinematic"}

DEFAULT_SUBTITLE_STYLE: dict[str, Any] = {
    "template": "classic",
    "fontFamily": "DejaVu Sans",
    "fontFile": "",
    "fontSize": 48,
    "color": "#FFFFFF",
    "backgroundColor": "#000000",
    "backgroundOpacity": 0.55,
    "outlineColor": "#000000",
    "outlineWidth": 3,
    "shadowColor": "#000000",
    "shadowOpacity": 0.75,
    "shadowX": 1,
    "shadowY": 1,
    "position": "bottom",
    "marginPercent": 5,
    "safeAreaPreview": True,
    "offsetSeconds": 0,
}

_SUBTITLE_TEMPLATE_OVERRIDES: dict[str, dict[str, Any]] = {
    "classic": {},
    "minimal": {
        "backgroundOpacity": 0,
        "outlineWidth": 0,
        "shadowOpacity": 0.8,
        "fontSize": 46,
    },
    "boxed": {
        "backgroundOpacity": 0.78,
        "outlineWidth": 0,
        "shadowOpacity": 0,
        "fontSize": 46,
    },
    "cinematic": {
        "color": "#FFE8B0",
        "backgroundOpacity": 0.3,
        "outlineWidth": 2,
        "shadowOpacity": 0.7,
        "fontSize": 52,
        "marginPercent": 7,
    },
}


class SubtitleCueInput(BaseModel):
    id: str | None = Field(default=None, max_length=128)
    startTime: float = Field(ge=0, le=86_400_000)
    endTime: float = Field(gt=0, le=86_400_000)
    text: str = Field(min_length=1, max_length=20_000)
    speaker: str | None = Field(default=None, max_length=256)
    words: list[dict[str, Any]] = Field(default_factory=list, max_length=10_000)


class SubtitleTrackInput(BaseModel):
    name: str = Field(default="字幕", min_length=1, max_length=256)
    language: str = Field(default="und", min_length=1, max_length=32)
    source: str = Field(default="manual", max_length=64)
    enabled: bool = True
    cues: list[SubtitleCueInput] = Field(default_factory=list, max_length=20_000)


class SubtitleTrackUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    language: str | None = Field(default=None, min_length=1, max_length=32)
    source: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    cues: list[SubtitleCueInput] | None = Field(default=None, max_length=20_000)


class SubtitleImportRequest(BaseModel):
    format: Literal["srt", "vtt"]
    text: str = Field(min_length=1, max_length=5_000_000)
    name: str = Field(default="导入字幕", min_length=1, max_length=256)
    language: str = Field(default="und", min_length=1, max_length=32)
    track_id: str | None = Field(default=None, max_length=128)


class SubtitleTimingCorrection(BaseModel):
    offsetSeconds: float = Field(default=0, ge=-86_400, le=86_400)
    scale: float = Field(default=1, gt=0.01, le=100)


class TranscriptionRequest(BaseModel):
    sourceUrl: str = Field(min_length=1, max_length=4_096)
    language: str | None = Field(default=None, max_length=32)
    model: str = Field(default="large-v3", max_length=256)
    name: str = Field(default="转写字幕", min_length=1, max_length=256)


class SubtitleStyleInput(BaseModel):
    template: Literal["classic", "minimal", "boxed", "cinematic"] = "classic"
    fontFamily: str = Field(default="DejaVu Sans", min_length=1, max_length=128)
    fontFile: str = Field(default="", max_length=4_096)
    fontSize: float = Field(default=48, ge=8, le=200)
    color: str = Field(default="#FFFFFF", min_length=4, max_length=9)
    backgroundColor: str = Field(default="#000000", min_length=4, max_length=9)
    backgroundOpacity: float = Field(default=0.55, ge=0, le=1)
    outlineColor: str = Field(default="#000000", min_length=4, max_length=9)
    outlineWidth: float = Field(default=3, ge=0, le=20)
    shadowColor: str = Field(default="#000000", min_length=4, max_length=9)
    shadowOpacity: float = Field(default=0.75, ge=0, le=1)
    shadowX: float = Field(default=1, ge=-20, le=20)
    shadowY: float = Field(default=1, ge=-20, le=20)
    position: Literal["top", "center", "bottom"] = "bottom"
    marginPercent: float = Field(default=5, ge=0, le=25)
    safeAreaPreview: bool = True
    offsetSeconds: float = Field(default=0, ge=-86_400, le=86_400)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_color(value: object, fallback: str) -> str:
    candidate = str(value or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", candidate):
        return candidate.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", candidate):
        return "#" + "".join(char * 2 for char in candidate[1:]).upper()
    return fallback


def normalize_subtitle_style(raw: object) -> dict[str, Any]:
    values = raw if isinstance(raw, dict) else {}
    template = str(values.get("template") or DEFAULT_SUBTITLE_STYLE["template"])
    if template not in _SUBTITLE_TEMPLATES:
        template = "classic"
    style = {**DEFAULT_SUBTITLE_STYLE, **_SUBTITLE_TEMPLATE_OVERRIDES.get(template, {}), **values}
    style["template"] = template
    style["fontFamily"] = re.sub(r"[^0-9A-Za-z\u00a0-\uffff ._-]", "", str(style.get("fontFamily") or "")).strip()[:128] or "DejaVu Sans"
    style["fontFile"] = str(style.get("fontFile") or "").strip()[:4_096]
    for field, fallback in (("color", "#FFFFFF"), ("backgroundColor", "#000000"), ("outlineColor", "#000000"), ("shadowColor", "#000000")):
        style[field] = _normalize_color(style.get(field), fallback)
    try:
        return SubtitleStyleInput.model_validate(style).model_dump()
    except ValueError:
        return SubtitleStyleInput.model_validate(DEFAULT_SUBTITLE_STYLE).model_dump()


def _lock(project_id: str) -> asyncio.Lock:
    return _PROJECT_LOCKS.setdefault(project_id, asyncio.Lock())


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id or "\0" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project = (root / project_id).resolve()
    if project.parent != root or not project.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _timeline_path(project_id: str) -> Path:
    return _project_dir(project_id) / "timeline.json"


def _default_timeline(project_id: str) -> dict[str, Any]:
    return {
        "projectId": project_id,
        "fps": 24,
        "format": {"aspectRatio": "16:9", "width": 1920, "height": 1080},
        "videoTracks": [],
        "audioTracks": [],
        "subtitleTracks": [],
        "subtitleStyle": normalize_subtitle_style(DEFAULT_SUBTITLE_STYLE),
    }


def _load_timeline(project_id: str) -> dict[str, Any]:
    path = _timeline_path(project_id)
    if not path.exists():
        return _default_timeline(project_id)
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Project timeline.json is invalid") from exc
    if not isinstance(timeline, dict):
        raise HTTPException(status_code=500, detail="Project timeline.json is invalid")
    if not isinstance(timeline.get("subtitleTracks"), list):
        timeline["subtitleTracks"] = []
    timeline["subtitleStyle"] = normalize_subtitle_style(timeline.get("subtitleStyle"))
    return timeline


def _save_timeline(project_id: str, timeline: dict[str, Any]) -> None:
    path = _timeline_path(project_id)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".timeline-subtitles-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(timeline, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save subtitle timeline") from exc


def _cue(cue: SubtitleCueInput, index: int) -> dict[str, Any]:
    start = max(0.0, float(cue.startTime))
    end = max(start + 0.01, float(cue.endTime))
    return {
        "id": cue.id or f"cue-{uuid.uuid4().hex}",
        "startTime": round(start, 3),
        "endTime": round(end, 3),
        "text": cue.text.strip(),
        "speaker": cue.speaker.strip() if cue.speaker and cue.speaker.strip() else None,
        "words": deepcopy(cue.words),
        "order": index,
    }


def _track(data: SubtitleTrackInput, track_id: str | None = None) -> dict[str, Any]:
    now = _now()
    return {
        "id": track_id or f"subtitle-{uuid.uuid4().hex}",
        "name": data.name.strip(),
        "language": data.language.strip(),
        "source": data.source.strip() or "manual",
        "enabled": data.enabled,
        "cues": [_cue(cue, index) for index, cue in enumerate(data.cues)],
        "createdAt": now,
        "updatedAt": now,
    }


def _normalize_track(track: dict[str, Any]) -> dict[str, Any]:
    cues = []
    for index, raw in enumerate(track.get("cues", [])):
        if not isinstance(raw, dict):
            continue
        try:
            start = max(0.0, float(raw.get("startTime", raw.get("start", 0))))
            end = max(start + 0.01, float(raw.get("endTime", raw.get("end", start + 1))))
        except (TypeError, ValueError):
            continue
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        cues.append({
            "id": str(raw.get("id") or f"cue-{uuid.uuid4().hex}"),
            "startTime": round(start, 3),
            "endTime": round(end, 3),
            "text": text,
            "speaker": str(raw["speaker"]).strip() if raw.get("speaker") else None,
            "words": raw.get("words", []) if isinstance(raw.get("words", []), list) else [],
            "order": index,
        })
    cues.sort(key=lambda item: (item["startTime"], item["endTime"], item["order"]))
    for index, cue in enumerate(cues):
        cue["order"] = index
    return {
        "id": str(track.get("id") or f"subtitle-{uuid.uuid4().hex}"),
        "name": str(track.get("name") or "字幕"),
        "language": str(track.get("language") or "und"),
        "source": str(track.get("source") or "manual"),
        "enabled": track.get("enabled") is not False,
        "cues": cues,
        "createdAt": str(track.get("createdAt") or _now()),
        "updatedAt": str(track.get("updatedAt") or _now()),
    }


def _find_track(timeline: dict[str, Any], track_id: str) -> dict[str, Any]:
    track = next((item for item in timeline.get("subtitleTracks", []) if isinstance(item, dict) and item.get("id") == track_id), None)
    if track is None:
        raise HTTPException(status_code=404, detail="Subtitle track not found")
    return track


_SRT_TIME = re.compile(r"(?P<h>\d{1,3}):(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{3})")


def _parse_timestamp(value: str) -> float:
    match = _SRT_TIME.search(value.strip())
    if not match:
        raise ValueError(f"Invalid subtitle timestamp: {value}")
    return int(match["h"]) * 3600 + int(match["m"]) * 60 + int(match["s"]) + int(match["ms"]) / 1000


def _parse_subtitle_text(text: str, fmt: Literal["srt", "vtt"]) -> list[dict[str, Any]]:
    source = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if fmt == "vtt":
        source = "\n".join(line for line in source.split("\n") if line.strip().upper() not in {"WEBVTT", "STYLE", "REGION"})
    blocks = re.split(r"\n\s*\n", source.strip())
    cues = []
    for block in blocks:
        lines = [line.rstrip() for line in block.split("\n")]
        timing_index = next((index for index, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        timing = lines[timing_index].split("-->", 1)
        try:
            start = _parse_timestamp(timing[0])
            end = _parse_timestamp(timing[1].split()[0])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if end <= start:
            raise HTTPException(status_code=422, detail="Subtitle cue end time must be after start time")
        body = "\n".join(lines[timing_index + 1:]).strip()
        if not body:
            continue
        speaker = None
        voice = re.match(r"<v\s+([^>]+)>(.*?)</v>\s*$", body, flags=re.S | re.I)
        if voice:
            speaker = voice.group(1).strip()
            body = voice.group(2).strip()
        body = re.sub(r"</?[^>]+>", "", body)
        cues.append({
            "id": f"cue-{uuid.uuid4().hex}",
            "startTime": start,
            "endTime": end,
            "text": body,
            "speaker": speaker,
            "words": [],
        })
    if not cues:
        raise HTTPException(status_code=422, detail="No valid subtitle cues found")
    return cues


def _format_timestamp(seconds: float, fmt: Literal["srt", "vtt"]) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1_000)
    separator = "." if fmt == "vtt" else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _export_subtitles(track: dict[str, Any], fmt: Literal["srt", "vtt"]) -> str:
    lines = ["WEBVTT", ""] if fmt == "vtt" else []
    for index, cue in enumerate(track.get("cues", []), start=1):
        if fmt == "srt":
            lines.append(str(index))
        lines.append(f"{_format_timestamp(float(cue['startTime']), fmt)} --> {_format_timestamp(float(cue['endTime']), fmt)}")
        speaker = str(cue.get("speaker") or "").strip()
        text = str(cue.get("text") or "")
        lines.extend((f"{speaker}: {text}" if speaker else text).splitlines() or [""])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _resolve_media_path(source_url: str, project_id: str) -> Path:
    clean = source_url.split("?", 1)[0]
    if "://" in clean:
        from urllib.parse import urlparse
        clean = urlparse(clean).path
    if clean.startswith("/assets/"):
        candidate = (VAULT_DIR / clean[len("/assets/"):]).resolve()
    elif clean.startswith("/api/assets/"):
        candidate = (VAULT_DIR / clean[len("/api/assets/"):]).resolve()
    else:
        candidate = Path(clean).expanduser().resolve()
    root = VAULT_DIR.resolve()
    if not candidate.is_file() or (candidate != root and root not in candidate.parents):
        raise HTTPException(status_code=404, detail="Subtitle source media not found in project assets")
    if not str(candidate.relative_to(root)).startswith(f"{project_id}/"):
        raise HTTPException(status_code=403, detail="Subtitle source media belongs to another project")
    return candidate


def _default_whisper_model() -> str:
    configured = os.getenv("WHISPER_MODEL_PATH", "").strip()
    if configured:
        return configured
    snapshot = Path("/mnt/v100-ssd/cache/huggingface/models--Systran--faster-whisper-large-v3/snapshots/edaa852ec7e145841d8ffdb056a99866b5f0a478")
    return str(snapshot) if (snapshot / "model.bin").exists() else "large-v3"


def _transcribe_media_sync(path: Path, model_name: str, language: str | None) -> list[dict[str, Any]]:
    """Use faster-whisper when installed, otherwise an explicitly configured Whisper venv."""
    try:
        from faster_whisper import WhisperModel  # type: ignore

        model = WhisperModel(
            model_name or _default_whisper_model(),
            device=os.getenv("WHISPER_DEVICE", "cuda"),
            compute_type=os.getenv("WHISPER_COMPUTE_TYPE", "float16"),
        )
        segments, _info = model.transcribe(str(path), language=language or None, word_timestamps=True)
        return [
            {
                "startTime": float(segment.start),
                "endTime": max(float(segment.end), float(segment.start) + 0.01),
                "text": segment.text.strip(),
                "speaker": getattr(segment, "speaker", None),
                "words": [
                    {"start": float(word.start), "end": float(word.end), "word": word.word}
                    for word in (getattr(segment, "words", None) or [])
                ],
            }
            for segment in segments
            if segment.text and segment.text.strip()
        ]
    except ImportError:
        pass

    whisper_python = os.getenv("WHISPER_PYTHON", "/mnt/v100-ssd/venvs/cosyvoice/bin/python")
    if not Path(whisper_python).is_file():
        raise RuntimeError("ASR unavailable: install faster-whisper or configure WHISPER_PYTHON")
    configured_model_path = os.getenv("WHISPER_MODEL_PATH", "").strip()
    fallback_model = os.getenv("WHISPER_OPENAI_MODEL", "").strip()
    if not fallback_model and configured_model_path and Path(configured_model_path).is_file():
        fallback_model = configured_model_path
    if not fallback_model:
        fallback_model = model_name or "base"
    if not configured_model_path and fallback_model in {"large", "large-v2", "large-v3"}:
        cached_faster_model = Path(_default_whisper_model())
        if cached_faster_model.is_dir() and (cached_faster_model / "model.bin").exists():
            raise RuntimeError(
                "ASR unavailable: the local large-v3 cache is faster-whisper format, "
                "but faster-whisper is not installed; install faster-whisper or set "
                "WHISPER_MODEL_PATH/WHISPER_OPENAI_MODEL to an OpenAI Whisper model"
            )
    script = r'''
import json, sys
import whisper
model = whisper.load_model(sys.argv[2], device="cuda" if __import__("torch").cuda.is_available() else "cpu")
result = model.transcribe(sys.argv[1], language=None if sys.argv[3] == "" else sys.argv[3], word_timestamps=True)
segments = []
for item in result.get("segments", []):
    text = (item.get("text") or "").strip()
    if text:
        segments.append({"startTime": item.get("start", 0), "endTime": item.get("end", 0), "text": text, "speaker": item.get("speaker"), "words": item.get("words", [])})
print(json.dumps(segments, ensure_ascii=False))
'''
    try:
        completed = subprocess.run(
            [whisper_python, "-c", script, str(path), fallback_model, language or ""],
            capture_output=True, text=True, timeout=900, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"ASR unavailable: {exc}") from exc
    if completed.returncode:
        message = completed.stderr.strip()[-1_500:] or "Whisper process failed"
        raise RuntimeError(f"ASR failed: {message}")
    try:
        result = json.loads(completed.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError) as exc:
        raise RuntimeError("ASR returned invalid segment JSON") from exc
    return result if isinstance(result, list) else []


@router.get("/{project_id}")
async def list_subtitle_tracks(project_id: str):
    _project_dir(project_id)
    timeline = _load_timeline(project_id)
    return {
        "project_id": project_id,
        "schema_version": _TIMELINE_SCHEMA_VERSION,
        "tracks": [_normalize_track(track) for track in timeline.get("subtitleTracks", [])],
        "style": normalize_subtitle_style(timeline.get("subtitleStyle")),
    }


@router.get("/{project_id}/style")
async def get_subtitle_style(project_id: str):
    _project_dir(project_id)
    return normalize_subtitle_style(_load_timeline(project_id).get("subtitleStyle"))


@router.put("/{project_id}/style")
async def update_subtitle_style(project_id: str, request: SubtitleStyleInput):
    _project_dir(project_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        current = normalize_subtitle_style(timeline.get("subtitleStyle"))
        current.update(request.model_dump(exclude_unset=True))
        timeline["subtitleStyle"] = normalize_subtitle_style(current)
        _save_timeline(project_id, timeline)
    return timeline["subtitleStyle"]


@router.post("/{project_id}/tracks", status_code=201)
async def create_subtitle_track(project_id: str, request: SubtitleTrackInput):
    _project_dir(project_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        track = _track(request)
        timeline["subtitleTracks"].append(track)
        _save_timeline(project_id, timeline)
    return track


@router.put("/{project_id}/tracks/{track_id}")
async def update_subtitle_track(project_id: str, track_id: str, request: SubtitleTrackUpdate):
    _project_dir(project_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        track = _find_track(timeline, track_id)
        updates = request.model_dump(exclude_unset=True)
        for key in ("name", "language", "source", "enabled"):
            if key in updates and updates[key] is not None:
                track[key] = updates[key]
        if request.cues is not None:
            track["cues"] = [_cue(cue, index) for index, cue in enumerate(request.cues)]
        track["updatedAt"] = _now()
        _save_timeline(project_id, timeline)
    return track


@router.delete("/{project_id}/tracks/{track_id}")
async def delete_subtitle_track(project_id: str, track_id: str):
    _project_dir(project_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        _find_track(timeline, track_id)
        timeline["subtitleTracks"] = [track for track in timeline["subtitleTracks"] if track.get("id") != track_id]
        _save_timeline(project_id, timeline)
    return {"status": "deleted", "track_id": track_id}


@router.post("/{project_id}/import", status_code=201)
async def import_subtitle_track(project_id: str, request: SubtitleImportRequest):
    _project_dir(project_id)
    cues = _parse_subtitle_text(request.text, request.format)
    track = _track(SubtitleTrackInput(name=request.name, language=request.language, source=f"import:{request.format}", cues=[SubtitleCueInput.model_validate(cue) for cue in cues]), request.track_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        if request.track_id:
            existing = _find_track(timeline, request.track_id)
            existing.update(track)
            track = existing
        else:
            timeline["subtitleTracks"].append(track)
        _save_timeline(project_id, timeline)
    return track


@router.get("/{project_id}/export")
async def export_subtitle_track(project_id: str, track_id: str, format: Literal["srt", "vtt"] = Query(default="srt")):
    _project_dir(project_id)
    track = _find_track(_load_timeline(project_id), track_id)
    content = _export_subtitles(track, format)
    filename = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(track.get("name") or "subtitles")).strip("_") or "subtitles"
    return PlainTextResponse(content, media_type="text/vtt" if format == "vtt" else "application/x-subrip", headers={"Content-Disposition": f'attachment; filename="{filename}.{format}"'})


@router.post("/{project_id}/tracks/{track_id}/timing")
async def correct_subtitle_timing(project_id: str, track_id: str, request: SubtitleTimingCorrection):
    _project_dir(project_id)
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        track = _find_track(timeline, track_id)
        for cue in track.get("cues", []):
            start = max(0.0, float(cue.get("startTime", 0)) * request.scale + request.offsetSeconds)
            end = max(start + 0.01, float(cue.get("endTime", start + 1)) * request.scale + request.offsetSeconds)
            cue["startTime"] = round(start, 3)
            cue["endTime"] = round(end, 3)
        track["cues"] = sorted(track.get("cues", []), key=lambda cue: (cue["startTime"], cue["endTime"]))
        track["updatedAt"] = _now()
        _save_timeline(project_id, timeline)
    return track


@router.post("/{project_id}/transcribe", status_code=201)
async def transcribe_subtitles(project_id: str, request: TranscriptionRequest):
    _project_dir(project_id)
    media_path = _resolve_media_path(request.sourceUrl, project_id)
    try:
        cues = await asyncio.to_thread(_transcribe_media_sync, media_path, request.model, request.language)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not cues:
        raise HTTPException(status_code=422, detail="ASR produced no subtitle cues")
    subtitle_cues = [SubtitleCueInput.model_validate(cue) for cue in cues]
    async with _lock(project_id):
        timeline = _load_timeline(project_id)
        track = _track(SubtitleTrackInput(name=request.name, language=request.language or "und", source="transcription", cues=subtitle_cues))
        timeline["subtitleTracks"].append(track)
        _save_timeline(project_id, timeline)
    return {"track": track, "model": request.model, "source_url": request.sourceUrl}
