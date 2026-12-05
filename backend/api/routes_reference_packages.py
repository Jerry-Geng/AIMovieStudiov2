"""Ordered multi-media reference packages for storyboard shots.

Packages are intentionally separate from the generated result and the shot's
asset bindings.  A package is an ordered, reviewable input bundle that can be
validated against the selected image or video driver's declared capabilities
before a generation request is submitted.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock
from core.drivers import get_image_driver, get_video_driver


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

ReferenceKind = Literal["character", "location", "prop", "style", "first_frame", "last_frame", "motion"]
ReferenceOperation = Literal["image", "video"]
ReferenceMediaType = Literal["image", "video"]

IMAGE_KINDS = {"character", "location", "prop", "style", "first_frame", "last_frame"}
VIDEO_KINDS = {"motion"}


class ReferencePackageEntry(BaseModel):
    id: str = Field(default_factory=lambda: f"ref-{uuid.uuid4().hex[:12]}", min_length=1, max_length=128)
    kind: ReferenceKind
    path: str = Field(min_length=1, max_length=2048)
    label: str = Field(default="", max_length=200)
    asset_id: Optional[str] = Field(default=None, max_length=128)
    media_type: ReferenceMediaType = "image"

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("reference path contains a NUL byte")
        return value.strip()


class ReferencePackageRequest(BaseModel):
    entries: List[ReferencePackageEntry] = Field(default_factory=list, max_length=32)
    expected_revision: Optional[int] = Field(default=None, ge=0)

    @field_validator("entries")
    @classmethod
    def validate_entries(cls, value: List[ReferencePackageEntry]) -> List[ReferencePackageEntry]:
        ids = [entry.id for entry in value]
        if len(set(ids)) != len(ids):
            raise ValueError("reference entry ids must be unique")
        paths = [entry.path for entry in value]
        if len(set(paths)) != len(paths):
            raise ValueError("reference paths must be unique within a package")
        for entry in value:
            if entry.kind == "motion" and entry.media_type != "video":
                raise ValueError("motion references must use media_type=video")
            if entry.kind != "motion" and entry.media_type != "image":
                raise ValueError(f"{entry.kind} references must use media_type=image")
        return value


class ReferencePackageValidationRequest(BaseModel):
    driver_id: str = Field(min_length=1, max_length=200)
    operation: ReferenceOperation = "image"


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _shots_path(project_id: str) -> Path:
    return _project_dir(project_id) / "shots.json"


def _packages_path(project_id: str) -> Path:
    return _project_dir(project_id) / "reference_packages.json"


def _load_shots(project_id: str) -> list[dict]:
    path = _shots_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shots: {exc}") from exc
    return payload if isinstance(payload, list) else []


def _assert_shot(project_id: str, shot_id: str) -> dict:
    shot = next((item for item in _load_shots(project_id) if item.get("id") == shot_id), None)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    return shot


def _load_packages(project_id: str) -> Dict[str, dict]:
    path = _packages_path(project_id)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read reference packages: {exc}") from exc
    return payload.get("shots", {}) if isinstance(payload, dict) and isinstance(payload.get("shots"), dict) else {}


def _save_packages(project_id: str, packages: Dict[str, dict]) -> None:
    path = _packages_path(project_id)
    temp_path = path.with_suffix(".json.tmp")
    payload = {"version": 1, "shots": packages}
    temp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp_path.replace(path)


def _empty_package(project_id: str, shot_id: str) -> dict:
    return {
        "project_id": project_id,
        "shot_id": shot_id,
        "revision": 0,
        "entries": [],
        "updated_at": None,
    }


def _package(project_id: str, shot_id: str, packages: Dict[str, dict]) -> dict:
    package = packages.get(shot_id) or _empty_package(project_id, shot_id)
    entries = package.get("entries") if isinstance(package, dict) else []
    return {
        "project_id": project_id,
        "shot_id": shot_id,
        "revision": int(package.get("revision", 0)),
        "entries": entries if isinstance(entries, list) else [],
        "updated_at": package.get("updated_at"),
    }


def _driver_info(driver_id: str, operation: ReferenceOperation):
    driver = get_image_driver(driver_id) if operation == "image" else get_video_driver(driver_id)
    if not driver:
        raise HTTPException(status_code=422, detail=f"Unknown {operation} driver: {driver_id}")
    return driver.get_info()


def _validation(package: dict, driver_id: str, operation: ReferenceOperation) -> dict:
    info = _driver_info(driver_id, operation)
    entries = package.get("entries", [])
    image_entries = [entry for entry in entries if entry.get("kind") in IMAGE_KINDS]
    content_image_entries = [entry for entry in entries if entry.get("kind") in {"character", "location", "prop", "style"}]
    video_entries = [entry for entry in entries if entry.get("kind") in VIDEO_KINDS]
    errors: list[str] = []
    warnings: list[str] = []
    first_count = sum(entry.get("kind") == "first_frame" for entry in entries)
    last_count = sum(entry.get("kind") == "last_frame" for entry in entries)

    if first_count > 1:
        errors.append("首帧最多只能有 1 个")
    if last_count > 1:
        errors.append("尾帧最多只能有 1 个")
    if operation == "image" and video_entries:
        errors.append("图片生成不接受运动视频参考，请切换为视频校验或移除运动参考")

    image_count = len(image_entries) if operation == "image" else len(content_image_entries)
    max_images = int(info.max_reference_images or 0)
    max_videos = int(info.max_reference_videos or 0)
    max_total = int(info.max_total_references or 0)
    if image_count > max_images:
        errors.append(f"驱动 {info.display_name} 最多支持 {max_images} 张参考图，当前需要 {image_count} 张")
    if operation == "video" and len(video_entries) > max_videos:
        errors.append(f"驱动 {info.display_name} 最多支持 {max_videos} 个运动视频参考，当前需要 {len(video_entries)} 个")
    if max_total and len(entries) > max_total:
        errors.append(f"驱动 {info.display_name} 最多支持 {max_total} 个参考输入，当前有 {len(entries)} 个")
    if operation == "video" and image_entries and "reference_to_video" not in info.supported_features:
        warnings.append("当前驱动未声明 reference_to_video；提交前请确认工作流仍接受图片参考")

    return {
        "valid": not errors,
        "driver_id": driver_id,
        "driver_name": info.display_name,
        "operation": operation,
        "limits": {
            "max_reference_images": max_images,
            "max_reference_videos": max_videos,
            "max_total_references": max_total,
        },
        "counts": {
            "image_references": image_count,
            "video_references": len(video_entries),
            "total_references": len(entries),
            "first_frames": first_count,
            "last_frames": last_count,
        },
        "errors": errors,
        "warnings": warnings,
    }


def _resolved(package: dict) -> dict:
    entries = package.get("entries", [])
    return {
        "image_paths": [entry["path"] for entry in entries if entry.get("kind") in {"character", "location", "prop", "style"}],
        "first_frame_path": next((entry["path"] for entry in entries if entry.get("kind") == "first_frame"), None),
        "last_frame_path": next((entry["path"] for entry in entries if entry.get("kind") == "last_frame"), None),
        "motion_paths": [entry["path"] for entry in entries if entry.get("kind") == "motion"],
    }


def _response(package: dict, driver_id: Optional[str] = None, operation: ReferenceOperation = "image") -> dict:
    payload = {**package, "resolved": _resolved(package)}
    if driver_id:
        payload["validation"] = _validation(package, driver_id, operation)
    else:
        payload["validation"] = None
    return payload


@router.get("/{project_id}/{shot_id}")
async def get_reference_package(project_id: str, shot_id: str):
    _assert_shot(project_id, shot_id)
    return _response(_package(project_id, shot_id, _load_packages(project_id)))


@router.put("/{project_id}/{shot_id}")
async def save_reference_package(project_id: str, shot_id: str, request: ReferencePackageRequest):
    _assert_shot(project_id, shot_id)
    async with _vault_write_lock():
        packages = _load_packages(project_id)
        current = _package(project_id, shot_id, packages)
        if request.expected_revision is not None and request.expected_revision != current["revision"]:
            raise HTTPException(
                status_code=409,
                detail={"message": "Reference package changed in another session", "current_revision": current["revision"]},
            )
        revision = current["revision"] + 1
        saved = {
            "project_id": project_id,
            "shot_id": shot_id,
            "revision": revision,
            "entries": [entry.model_dump() for entry in request.entries],
            "updated_at": datetime.utcnow().isoformat(),
        }
        packages[shot_id] = saved
        _save_packages(project_id, packages)
        return _response(saved)


@router.post("/{project_id}/{shot_id}/validate")
async def validate_reference_package(project_id: str, shot_id: str, request: ReferencePackageValidationRequest):
    _assert_shot(project_id, shot_id)
    package = _package(project_id, shot_id, _load_packages(project_id))
    return _response(package, request.driver_id, request.operation)
