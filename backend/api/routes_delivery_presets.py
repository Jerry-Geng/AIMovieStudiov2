"""Project-scoped delivery presets for repeatable final exports."""

import copy
import json
import re
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"
PRESETS_FILENAME = "delivery_presets.json"

Container = Literal["mp4", "mov", "webm"]
SubtitleMode = Literal["burn_in", "none"]
FpsMode = Literal["source", "fixed"]


class DeliveryPresetInput(BaseModel):
    preset_id: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(default="custom", min_length=1, max_length=64)
    width: Optional[int] = Field(default=None, ge=256, le=8192)
    height: Optional[int] = Field(default=None, ge=256, le=8192)
    aspect_ratio: str = Field(default="source", max_length=32)
    fps_mode: FpsMode = "source"
    fps: int = Field(default=24, ge=1, le=120)
    video_codec: str = Field(default="libx264", max_length=64)
    video_preset: str = Field(default="medium", max_length=32)
    crf: int = Field(default=18, ge=0, le=51)
    video_bitrate: Optional[str] = Field(default=None, max_length=32)
    audio_codec: str = Field(default="aac", max_length=64)
    audio_bitrate: str = Field(default="192k", max_length=32)
    audio_sample_rate: int = Field(default=48000, ge=8000, le=192000)
    audio_channels: int = Field(default=2, ge=1, le=8)
    pixel_format: str = Field(default="yuv420p", max_length=32)
    container: Container = "mp4"
    subtitle_mode: SubtitleMode = "burn_in"
    notes: str = Field(default="", max_length=1000)

    @field_validator("preset_id", "name", "category", "aspect_ratio", "video_codec", "video_preset", "video_bitrate", "audio_codec", "audio_bitrate", "pixel_format", "notes")
    @classmethod
    def clean_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("delivery preset fields cannot contain a NUL byte")
        return value.strip() if value is not None else None


BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "source": {
        "id": "source", "name": "Source timeline", "category": "source", "width": None, "height": None,
        "aspect_ratio": "source", "fps_mode": "source", "fps": 24, "video_codec": "libx264", "video_preset": "medium",
        "crf": 18, "video_bitrate": None, "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "Use timeline format and frame rate",
    },
    "720p": {
        "id": "720p", "name": "HD 720p", "category": "legacy", "width": 1280, "height": 720,
        "aspect_ratio": "16:9", "fps_mode": "source", "fps": 24, "video_codec": "libx264", "video_preset": "medium",
        "crf": 20, "video_bitrate": None, "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "Compatibility preset",
    },
    "1080p": {
        "id": "1080p", "name": "Full HD 1080p", "category": "legacy", "width": 1920, "height": 1080,
        "aspect_ratio": "16:9", "fps_mode": "source", "fps": 24, "video_codec": "libx264", "video_preset": "medium",
        "crf": 18, "video_bitrate": None, "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "Compatibility preset",
    },
    "4k": {
        "id": "4k", "name": "4K UHD", "category": "legacy", "width": 3840, "height": 2160,
        "aspect_ratio": "16:9", "fps_mode": "source", "fps": 24, "video_codec": "libx264", "video_preset": "medium",
        "crf": 18, "video_bitrate": None, "audio_codec": "aac", "audio_bitrate": "256k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "Compatibility preset",
    },
    "master_landscape": {
        "id": "master_landscape", "name": "母版·横屏", "category": "master", "width": 1920, "height": 1080,
        "aspect_ratio": "16:9", "fps_mode": "source", "fps": 24, "video_codec": "libx264", "video_preset": "slow",
        "crf": 16, "video_bitrate": None, "audio_codec": "aac", "audio_bitrate": "320k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mov", "subtitle_mode": "burn_in", "notes": "横屏交付母版",
    },
    "social_vertical": {
        "id": "social_vertical", "name": "社交·竖屏", "category": "social", "width": 1080, "height": 1920,
        "aspect_ratio": "9:16", "fps_mode": "fixed", "fps": 30, "video_codec": "libx264", "video_preset": "medium",
        "crf": 20, "video_bitrate": "8M", "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "短视频竖屏交付",
    },
    "social_square": {
        "id": "social_square", "name": "社交·方形", "category": "social", "width": 1080, "height": 1080,
        "aspect_ratio": "1:1", "fps_mode": "fixed", "fps": 30, "video_codec": "libx264", "video_preset": "medium",
        "crf": 20, "video_bitrate": "8M", "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "方形社交媒体交付",
    },
    "social_landscape": {
        "id": "social_landscape", "name": "社交·横屏", "category": "social", "width": 1920, "height": 1080,
        "aspect_ratio": "16:9", "fps_mode": "fixed", "fps": 30, "video_codec": "libx264", "video_preset": "medium",
        "crf": 20, "video_bitrate": "10M", "audio_codec": "aac", "audio_bitrate": "192k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "横屏社交媒体交付",
    },
    "trailer_landscape": {
        "id": "trailer_landscape", "name": "预告片·横屏", "category": "trailer", "width": 1920, "height": 1080,
        "aspect_ratio": "16:9", "fps_mode": "fixed", "fps": 24, "video_codec": "libx264", "video_preset": "slow",
        "crf": 18, "video_bitrate": "12M", "audio_codec": "aac", "audio_bitrate": "320k", "audio_sample_rate": 48000,
        "audio_channels": 2, "pixel_format": "yuv420p", "container": "mp4", "subtitle_mode": "burn_in", "notes": "预告片交付",
    },
}


def _project_dir(project_id: str, vault_dir: Optional[Path] = None) -> Path:
    vault_dir = vault_dir or VAULT_DIR
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = vault_dir.resolve()
    project_dir = (vault_dir / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _preset_path(project_id: str, vault_dir: Optional[Path] = None) -> Path:
    return _project_dir(project_id, vault_dir) / PRESETS_FILENAME


def _load_custom_presets(project_id: str, vault_dir: Optional[Path] = None) -> list[dict]:
    path = _preset_path(project_id, vault_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read delivery presets: {exc}") from exc
    values = payload.get("presets") if isinstance(payload, dict) else payload
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def _save_custom_presets(project_id: str, presets: list[dict], vault_dir: Optional[Path] = None) -> None:
    path = _preset_path(project_id, vault_dir)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"version": 1, "presets": presets}, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _safe_id(value: str) -> str:
    result = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-_").lower()
    return result[:64]


def _normalise_custom(payload: dict, preset_id: Optional[str] = None) -> dict:
    value = dict(payload)
    value["id"] = preset_id or value.get("id") or value.get("preset_id")
    if not value["id"] or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", str(value["id"])):
        raise HTTPException(status_code=422, detail="Preset id must contain only letters, numbers, underscore or hyphen")
    value.pop("preset_id", None)
    value.setdefault("category", "custom")
    value.setdefault("aspect_ratio", "source")
    value.setdefault("fps_mode", "source")
    value.setdefault("fps", 24)
    value.setdefault("video_codec", "libx264")
    value.setdefault("video_preset", "medium")
    value.setdefault("crf", 18)
    value.setdefault("audio_codec", "aac")
    value.setdefault("audio_bitrate", "192k")
    value.setdefault("audio_sample_rate", 48000)
    value.setdefault("audio_channels", 2)
    value.setdefault("pixel_format", "yuv420p")
    value.setdefault("container", "mp4")
    value.setdefault("subtitle_mode", "burn_in")
    value.setdefault("notes", "")
    if value.get("fps_mode") not in {"source", "fixed"} or value.get("container") not in {"mp4", "mov", "webm"} or value.get("subtitle_mode") not in {"burn_in", "none"}:
        raise HTTPException(status_code=422, detail="Invalid delivery preset mode")
    if value.get("width") is not None and (int(value["width"]) < 256 or int(value["width"]) > 8192):
        raise HTTPException(status_code=422, detail="Preset width must be between 256 and 8192")
    if value.get("height") is not None and (int(value["height"]) < 256 or int(value["height"]) > 8192):
        raise HTTPException(status_code=422, detail="Preset height must be between 256 and 8192")
    return value


def list_delivery_presets(project_id: str, vault_dir: Optional[Path] = None) -> list[dict]:
    _project_dir(project_id, vault_dir)
    customs = _load_custom_presets(project_id, vault_dir)
    return [copy.deepcopy(value) for value in BUILTIN_PRESETS.values()] + customs


def resolve_delivery_preset(project_id: str, preset_id: str, timeline: dict, vault_dir: Optional[Path] = None) -> Optional[dict]:
    candidate = BUILTIN_PRESETS.get(preset_id)
    if candidate is None:
        candidate = next((item for item in _load_custom_presets(project_id, vault_dir) if item.get("id") == preset_id), None)
    if candidate is None:
        return None
    result = copy.deepcopy(candidate)
    if result.get("width") is None:
        result["width"] = (timeline.get("format") or {}).get("width", 1920)
    if result.get("height") is None:
        result["height"] = (timeline.get("format") or {}).get("height", 1080)
    result["fps"] = int(timeline.get("fps", 24)) if result.get("fps_mode") == "source" else int(result.get("fps", 24))
    return result


@router.get("/{project_id}")
async def get_delivery_presets(project_id: str):
    return {"project_id": project_id, "presets": list_delivery_presets(project_id)}


@router.post("/{project_id}")
async def create_delivery_preset(project_id: str, request: DeliveryPresetInput):
    _project_dir(project_id)
    preset_id = _safe_id(request.preset_id or request.name)
    if not preset_id or preset_id in BUILTIN_PRESETS:
        raise HTTPException(status_code=409, detail="Preset id conflicts with a built-in preset")
    custom = _normalise_custom(request.model_dump(), preset_id)
    presets = _load_custom_presets(project_id)
    if any(item.get("id") == preset_id for item in presets):
        raise HTTPException(status_code=409, detail="Delivery preset already exists")
    presets.append(custom)
    _save_custom_presets(project_id, presets)
    return custom


@router.put("/{project_id}/{preset_id}")
async def update_delivery_preset(project_id: str, preset_id: str, request: DeliveryPresetInput):
    _project_dir(project_id)
    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(status_code=409, detail="Built-in delivery presets cannot be modified")
    presets = _load_custom_presets(project_id)
    if not any(item.get("id") == preset_id for item in presets):
        raise HTTPException(status_code=404, detail="Delivery preset not found")
    updated = _normalise_custom(request.model_dump(), preset_id)
    for index, item in enumerate(presets):
        if item.get("id") == preset_id:
            presets[index] = updated
    _save_custom_presets(project_id, presets)
    return updated


@router.delete("/{project_id}/{preset_id}")
async def delete_delivery_preset(project_id: str, preset_id: str):
    _project_dir(project_id)
    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(status_code=409, detail="Built-in delivery presets cannot be deleted")
    presets = _load_custom_presets(project_id)
    remaining = [item for item in presets if item.get("id") != preset_id]
    if len(remaining) == len(presets):
        raise HTTPException(status_code=404, detail="Delivery preset not found")
    _save_custom_presets(project_id, remaining)
    return {"status": "deleted", "preset_id": preset_id}
