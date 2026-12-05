"""Deterministic, reviewable editing suggestions for the production timeline."""

from __future__ import annotations

import asyncio
import json
import math
import re
import tempfile
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "timeline_suggestions"
_PROJECT_LOCKS: dict[str, asyncio.Lock] = {}


class BeatMarker(BaseModel):
    time: float = Field(ge=0, le=86_400_000)
    strength: float = Field(default=1, ge=0, le=1)
    label: str | None = Field(default=None, max_length=128)


class SuggestionOptions(BaseModel):
    maxShotDuration: float = Field(default=8, gt=0.1, le=86_400)
    gapThreshold: float = Field(default=0.35, ge=0, le=86_400)
    beatToleranceSeconds: float = Field(default=0.35, ge=0, le=10)
    beatIntervalSeconds: float | None = Field(default=None, gt=0.1, le=60)
    snapToBeat: bool = True
    compactGaps: bool = True
    maxOperations: int = Field(default=100, ge=1, le=500)


class AnalyzeTimelineRequest(BaseModel):
    timeline: dict[str, Any] | None = None
    beatMarkers: list[BeatMarker] = Field(default_factory=list, max_length=100_000)
    options: SuggestionOptions = Field(default_factory=SuggestionOptions)


class ApplySuggestionRequest(BaseModel):
    operationIds: list[str] | None = Field(default=None, max_length=500)
    expectedBaseHash: str | None = Field(default=None, min_length=8, max_length=128)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _lock(project_id: str) -> asyncio.Lock:
    return _PROJECT_LOCKS.setdefault(project_id, asyncio.Lock())


def _validate_project_id(project_id: str) -> None:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id or "\0" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")


def _project_dir(project_id: str) -> Path:
    _validate_project_id(project_id)
    root = VAULT_DIR.resolve()
    project = (root / project_id).resolve()
    if project.parent != root or not project.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _timeline_path(project_id: str) -> Path:
    return _project_dir(project_id) / "timeline.json"


def _load_timeline(project_id: str) -> dict[str, Any]:
    path = _timeline_path(project_id)
    if not path.exists():
        return {
            "projectId": project_id,
            "fps": 24,
            "format": {"aspectRatio": "16:9", "width": 1920, "height": 1080},
            "videoTracks": [],
            "audioTracks": [],
            "subtitleTracks": [],
        }
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Project timeline.json is invalid") from exc
    if not isinstance(timeline, dict):
        raise HTTPException(status_code=500, detail="Project timeline.json is invalid")
    timeline.setdefault("projectId", project_id)
    return timeline


def _save_timeline(project_id: str, timeline: dict[str, Any]) -> None:
    path = _timeline_path(project_id)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".timeline-suggestion-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(timeline, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
        temporary_path.replace(path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save timeline") from exc


def _canonical_hash(value: object) -> str:
    import hashlib

    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _float(value: object, fallback: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return fallback
    return result if math.isfinite(result) else fallback


def _clip_duration(clip: dict[str, Any]) -> float:
    trim_in = max(0, _float(clip.get("trimInSeconds")))
    trim_out = _float(clip.get("trimOutSeconds"), -1)
    if trim_out > trim_in:
        duration = trim_out - trim_in
    else:
        duration = _float(clip.get("mediaDurationSeconds"), 5)
    speed = _float(clip.get("speed"), 1) or 1
    return max(0.01, duration / abs(speed))


def _video_clips(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for track_index, track in enumerate(timeline.get("videoTracks", [])):
        if not isinstance(track, dict):
            continue
        track_id = str(track.get("id") or f"video-{track_index}")
        for clip_index, clip in enumerate(track.get("clips", [])):
            if not isinstance(clip, dict):
                continue
            if not clip.get("id"):
                continue
            start = max(0, _float(clip.get("startTime")))
            duration = _clip_duration(clip)
            result.append({
                "trackId": track_id,
                "trackIndex": track_index,
                "clipIndex": clip_index,
                "clipId": str(clip.get("id") or f"clip-{track_index}-{clip_index}"),
                "clip": clip,
                "start": start,
                "end": start + duration,
                "duration": duration,
            })
    return sorted(result, key=lambda item: (item["start"], item["trackIndex"], item["clipIndex"]))


def _audio_clips(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for track_index, track in enumerate(timeline.get("audioTracks", [])):
        if not isinstance(track, dict):
            continue
        for clip_index, clip in enumerate(track.get("clips", [])):
            if isinstance(clip, dict):
                result.append({
                    "trackIndex": track_index,
                    "clipIndex": clip_index,
                    "clip": clip,
                    "start": max(0, _float(clip.get("startTime"))),
                })
    return result


def _dialogue_cues(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for track in timeline.get("subtitleTracks", []):
        if not isinstance(track, dict) or track.get("enabled") is False:
            continue
        for cue in track.get("cues", []):
            if not isinstance(cue, dict):
                continue
            start = max(0, _float(cue.get("startTime")))
            end = max(start + 0.01, _float(cue.get("endTime"), start + 1))
            if str(cue.get("text") or "").strip():
                result.append({"start": start, "end": end, "text": str(cue.get("text"))})
    return sorted(result, key=lambda cue: (cue["start"], cue["end"]))


def _beat_markers(timeline: dict[str, Any], requested: list[BeatMarker], interval: float | None, content_end: float) -> list[dict[str, Any]]:
    markers = [{"time": marker.time, "strength": marker.strength, "label": marker.label} for marker in requested]
    for item in _audio_clips(timeline):
        raw_markers = item["clip"].get("beatMarkers", [])
        if not isinstance(raw_markers, list):
            continue
        for raw in raw_markers:
            if isinstance(raw, dict):
                value = raw.get("time")
                strength = _float(raw.get("strength"), 1)
                label = raw.get("label")
            else:
                value = raw
                strength, label = 1, None
            time = _float(value, -1)
            if time >= 0:
                markers.append({"time": time, "strength": strength, "label": label})
    if interval:
        marker = 0.0
        while marker <= content_end + 0.001 and len(markers) < 100_000:
            markers.append({"time": round(marker, 3), "strength": 0.5, "label": "grid"})
            marker += interval
    deduped: dict[float, dict[str, Any]] = {}
    for marker in markers:
        time = round(max(0, _float(marker.get("time"))), 3)
        deduped[time] = {**marker, "time": time}
    return [deduped[key] for key in sorted(deduped)]


def _dialogue_count(item: dict[str, Any], cues: list[dict[str, Any]]) -> int:
    return sum(1 for cue in cues if cue["start"] < item["end"] and cue["end"] > item["start"])


def _nearest_marker(time: float, markers: list[dict[str, Any]], tolerance: float) -> dict[str, Any] | None:
    candidates = [marker for marker in markers if abs(marker["time"] - time) <= tolerance]
    return min(candidates, key=lambda marker: abs(marker["time"] - time), default=None)


def _operation(item: dict[str, Any], after_start: float, reason: str, category: str, confidence: float) -> dict[str, Any]:
    before = {"startTime": round(item["start"], 3)}
    after = {"startTime": round(max(0, after_start), 3)}
    return {
        "id": f"op-{uuid.uuid4().hex[:12]}",
        "type": "update_clip",
        "trackType": "video",
        "trackId": item["trackId"],
        "clipId": item["clipId"],
        "before": before,
        "after": after,
        "reason": reason,
        "category": category,
        "confidence": round(max(0, min(1, confidence)), 3),
    }


def _build_suggestion(project_id: str, timeline: dict[str, Any], request: AnalyzeTimelineRequest) -> dict[str, Any]:
    clips = _video_clips(timeline)
    audio = _audio_clips(timeline)
    cues = _dialogue_cues(timeline)
    content_end = max((item["end"] for item in clips), default=0)
    markers = _beat_markers(timeline, request.beatMarkers, request.options.beatIntervalSeconds, content_end)
    options = request.options
    operations: list[dict[str, Any]] = []
    operation_clip_ids: set[str] = set()
    insights: list[dict[str, Any]] = []
    long_shot_count = 0
    gap_count = 0

    for item in clips:
        dialogue_count = _dialogue_count(item, cues)
        if item["duration"] > options.maxShotDuration:
            long_shot_count += 1
            insights.append({
                "id": f"insight-{uuid.uuid4().hex[:12]}",
                "kind": "dialogue_pacing" if dialogue_count else "shot_duration",
                "clipId": item["clipId"],
                "severity": "medium" if dialogue_count else "low",
                "message": (
                    f"镜头时长 {item['duration']:.2f}s，包含 {dialogue_count} 条对白 cue，建议在对白边界人工拆镜。"
                    if dialogue_count else
                    f"镜头时长 {item['duration']:.2f}s，超过建议上限 {options.maxShotDuration:g}s。"
                ),
            })

        if options.snapToBeat and markers:
            marker = _nearest_marker(item["start"], markers, options.beatToleranceSeconds)
            if marker and abs(marker["time"] - item["start"]) > 0.01 and item["clipId"] not in operation_clip_ids:
                operations.append(_operation(
                    item,
                    marker["time"],
                    f"将镜头起点吸附到音乐节拍 {marker['time']:.3f}s，保持当前镜头顺序和时长。",
                    "beat_alignment",
                    0.82 if marker.get("strength", 1) >= 0.75 else 0.68,
                ))
                operation_clip_ids.add(item["clipId"])

    for previous, current in zip(clips, clips[1:]):
        gap = current["start"] - previous["end"]
        if gap <= options.gapThreshold:
            continue
        gap_count += 1
        if options.compactGaps and current["clipId"] not in operation_clip_ids:
            operations.append(_operation(
                current,
                previous["end"],
                f"场景顺序中两个镜头之间存在 {gap:.2f}s 空隙，建议收拢到上一镜结束处。",
                "gap_compaction",
                0.72,
            ))
            operation_clip_ids.add(current["clipId"])
        else:
            insights.append({
                "id": f"insight-{uuid.uuid4().hex[:12]}",
                "kind": "timeline_gap",
                "clipId": current["clipId"],
                "severity": "low",
                "message": f"与上一镜之间有 {gap:.2f}s 空隙，已由节拍建议占用或需要人工确认。",
            })

    if len(clips) > 1:
        scene_ids = [str(item["clip"].get("sceneId") or "") for item in clips]
        changes = sum(1 for left, right in zip(scene_ids, scene_ids[1:]) if left and right and left != right)
        if changes:
            insights.append({
                "id": f"insight-{uuid.uuid4().hex[:12]}",
                "kind": "scene_order",
                "severity": "info",
                "message": f"检测到 {changes} 处场景边界；建议保留边界附近的节拍和对白停顿，不自动跨场景重排。",
            })

    operations = operations[:options.maxOperations]
    base_hash = _canonical_hash(timeline)
    suggestion_id = f"suggestion-{uuid.uuid4().hex[:12]}"
    return {
        "id": suggestion_id,
        "project_id": project_id,
        "status": "proposed",
        "created_at": _now(),
        "base_hash": base_hash,
        "summary": f"分析 {len(clips)} 个画面镜头、{len(audio)} 个音频片段和 {len(cues)} 条对白 cue，提出 {len(operations)} 个可应用调整。",
        "metrics": {
            "video_clip_count": len(clips),
            "audio_clip_count": len(audio),
            "dialogue_cue_count": len(cues),
            "beat_marker_count": len(markers),
            "long_shot_count": long_shot_count,
            "gap_count": gap_count,
            "operation_count": len(operations),
        },
        "options": options.model_dump(),
        "operations": operations,
        "insights": insights,
    }


def _suggestion_dir(project_id: str) -> Path:
    _project_dir(project_id)
    return STATE_DIR / project_id


def _suggestion_path(project_id: str, suggestion_id: str) -> Path:
    if not re.fullmatch(r"suggestion-[0-9a-f]{12}", suggestion_id):
        raise HTTPException(status_code=404, detail="Suggestion not found")
    return _suggestion_dir(project_id) / f"{suggestion_id}.json"


def _save_suggestion(suggestion: dict[str, Any]) -> None:
    path = _suggestion_path(suggestion["project_id"], suggestion["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary_path = Path(file.name)
            json.dump(suggestion, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
        temporary_path.replace(path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save timeline suggestion") from exc


def _load_suggestion(project_id: str, suggestion_id: str) -> dict[str, Any]:
    path = _suggestion_path(project_id, suggestion_id)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Suggestion not found") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Suggestion file is invalid") from exc
    if not isinstance(value, dict) or value.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    return value


def _find_clip(timeline: dict[str, Any], track_id: str, clip_id: str) -> dict[str, Any] | None:
    for track in timeline.get("videoTracks", []):
        if isinstance(track, dict) and str(track.get("id")) == track_id:
            for clip in track.get("clips", []):
                if isinstance(clip, dict) and str(clip.get("id")) == clip_id:
                    return clip
    return None


def _same_value(left: object, right: object) -> bool:
    if isinstance(left, (int, float)) or isinstance(right, (int, float)):
        return abs(_float(left) - _float(right)) < 0.001
    return left == right


@router.post("/{project_id}/analyze", status_code=201)
async def analyze_timeline(project_id: str, request: AnalyzeTimelineRequest):
    _project_dir(project_id)
    timeline = deepcopy(request.timeline) if request.timeline is not None else _load_timeline(project_id)
    if not isinstance(timeline.get("videoTracks", []), list) or not isinstance(timeline.get("audioTracks", []), list):
        raise HTTPException(status_code=422, detail="Invalid timeline tracks")
    suggestion = _build_suggestion(project_id, timeline, request)
    async with _lock(project_id):
        _save_suggestion(suggestion)
    return suggestion


@router.get("/{project_id}")
async def list_timeline_suggestions(
    project_id: str,
    status: Literal["proposed", "applied", "rejected"] | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    suggestion_dir = _suggestion_dir(project_id)
    if not suggestion_dir.exists():
        return {"project_id": project_id, "suggestions": []}
    values = []
    for path in sorted(suggestion_dir.glob("suggestion-*.json"), reverse=True):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(value, dict) and (status is None or value.get("status") == status):
            values.append(value)
        if len(values) >= limit:
            break
    return {"project_id": project_id, "suggestions": values}


@router.get("/{project_id}/{suggestion_id}")
async def get_timeline_suggestion(project_id: str, suggestion_id: str):
    _project_dir(project_id)
    return _load_suggestion(project_id, suggestion_id)


@router.post("/{project_id}/{suggestion_id}/reject")
async def reject_timeline_suggestion(project_id: str, suggestion_id: str):
    _project_dir(project_id)
    async with _lock(project_id):
        suggestion = _load_suggestion(project_id, suggestion_id)
        if suggestion.get("status") != "proposed":
            raise HTTPException(status_code=409, detail="Only proposed suggestions can be rejected")
        suggestion["status"] = "rejected"
        suggestion["rejected_at"] = _now()
        _save_suggestion(suggestion)
    return suggestion


@router.post("/{project_id}/{suggestion_id}/apply")
async def apply_timeline_suggestion(project_id: str, suggestion_id: str, request: ApplySuggestionRequest):
    _project_dir(project_id)
    async with _lock(project_id):
        suggestion = _load_suggestion(project_id, suggestion_id)
        if suggestion.get("status") != "proposed":
            raise HTTPException(status_code=409, detail="Only proposed suggestions can be applied")
        timeline = _load_timeline(project_id)
        current_hash = _canonical_hash(timeline)
        expected_hash = request.expectedBaseHash or suggestion.get("base_hash")
        if current_hash != expected_hash:
            raise HTTPException(status_code=409, detail="Timeline changed since this suggestion was generated; analyze again")

        selected = set(request.operationIds) if request.operationIds is not None else None
        applied_ids = []
        for operation in suggestion.get("operations", []):
            if selected is not None and operation.get("id") not in selected:
                continue
            if operation.get("type") != "update_clip" or operation.get("trackType") != "video":
                raise HTTPException(status_code=422, detail="Unsupported timeline suggestion operation")
            clip = _find_clip(timeline, str(operation.get("trackId")), str(operation.get("clipId")))
            if clip is None:
                raise HTTPException(status_code=409, detail=f"Clip {operation.get('clipId')} no longer exists")
            for field, expected in (operation.get("before") or {}).items():
                if not _same_value(clip.get(field, 0), expected):
                    raise HTTPException(status_code=409, detail=f"Clip {operation.get('clipId')} changed before applying the suggestion")
            for field, value in (operation.get("after") or {}).items():
                if field not in {"startTime", "speed", "trimInSeconds", "trimOutSeconds"}:
                    raise HTTPException(status_code=422, detail=f"Unsupported patch field: {field}")
                clip[field] = value
            applied_ids.append(operation["id"])

        _save_timeline(project_id, timeline)
        suggestion["status"] = "applied"
        suggestion["applied_at"] = _now()
        suggestion["applied_operation_ids"] = applied_ids
        suggestion["result_hash"] = _canonical_hash(timeline)
        _save_suggestion(suggestion)
    return {"suggestion": suggestion, "timeline": timeline, "applied_operation_ids": applied_ids}
