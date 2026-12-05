"""Persistent multi-view and panorama result metadata for storyboard shots.

The image generators own the actual pixels. This route owns the production
provenance around those pixels: view type, source frame, source shot, model,
prompt and optional asset binding. It never opens or decodes media.
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

ViewVariantKind = Literal["camera_angle", "panorama"]


class ViewVariantRecord(BaseModel):
    """One generated view linked back to its single-image source."""

    id: Optional[str] = Field(default=None, max_length=128)
    kind: ViewVariantKind
    label: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=2048)
    source_shot_id: str = Field(min_length=1, max_length=128)
    source_image_path: str = Field(min_length=1, max_length=2048)
    model_id: str = Field(min_length=1, max_length=200)
    prompt: str = Field(default="", max_length=8000)
    angle: Optional[str] = Field(default=None, max_length=80)
    projection: Optional[str] = Field(default=None, max_length=80)
    asset_id: Optional[str] = Field(default=None, max_length=128)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("id", "label", "path", "source_shot_id", "source_image_path", "model_id", "prompt", "angle", "projection", "asset_id")
    @classmethod
    def reject_nul_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("view variant fields cannot contain a NUL byte")
        return value.strip() if value is not None else None


class ViewVariantBatchRequest(BaseModel):
    variants: List[ViewVariantRecord] = Field(min_length=1, max_length=32)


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


def _load_shots(project_id: str) -> List[dict]:
    path = _shots_path(project_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Shots not found")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shots: {exc}") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="Invalid shots index")
    return payload


def _save_shots(project_id: str, shots: List[dict]) -> None:
    path = _shots_path(project_id)
    temporary = path.with_name(f"{path.name}.view-variants-tmp")
    temporary.write_text(json.dumps(shots, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temporary.replace(path)


def _validate_media_path(path: str) -> None:
    normalized = path.replace("\\", "/")
    if any(part == ".." for part in normalized.split("/")):
        raise HTTPException(status_code=422, detail="view variant paths cannot contain parent traversal")


def _public_variant(record: dict) -> dict:
    return dict(record)


@router.get("/{project_id}/{shot_id}")
async def list_view_variants(project_id: str, shot_id: str):
    _project_dir(project_id)
    shots = _load_shots(project_id)
    shot = next((item for item in shots if item.get("id") == shot_id), None)
    if shot is None:
        raise HTTPException(status_code=404, detail="Shot not found")
    variants = shot.get("view_variants") if isinstance(shot.get("view_variants"), list) else []
    return {"project_id": project_id, "shot_id": shot_id, "variants": [_public_variant(item) for item in variants]}


@router.post("/{project_id}/{shot_id}")
async def register_view_variants(project_id: str, shot_id: str, request: ViewVariantBatchRequest):
    """Upsert generated views and retain their exact source provenance."""
    _project_dir(project_id)
    for variant in request.variants:
        if variant.source_shot_id != shot_id:
            raise HTTPException(status_code=422, detail="source_shot_id must match the target shot")
        _validate_media_path(variant.path)
        _validate_media_path(variant.source_image_path)

    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((item for item in shots if item.get("id") == shot_id), None)
        if shot is None:
            raise HTTPException(status_code=404, detail="Shot not found")

        current = shot.get("view_variants") if isinstance(shot.get("view_variants"), list) else []
        by_id = {
            item.get("id"): item for item in current
            if isinstance(item, dict) and item.get("id")
        }
        now = datetime.now(timezone.utc).isoformat()
        for variant in request.variants:
            record = variant.model_dump(mode="json")
            record["id"] = record.get("id") or f"view-{uuid.uuid4().hex[:12]}"
            record["registered_at"] = now
            by_id[record["id"]] = record

            # Keep the legacy angle_images map in sync for existing consumers.
            if record["kind"] == "camera_angle" and record.get("angle"):
                angle_images = shot.get("angle_images") if isinstance(shot.get("angle_images"), dict) else {}
                angle_images[record["angle"]] = record["path"]
                shot["angle_images"] = angle_images
            if record["kind"] == "panorama":
                shot["panorama_path"] = record["path"]

        shot["view_variants"] = list(by_id.values())
        shot["updated_at"] = now
        _save_shots(project_id, shots)

    return {
        "project_id": project_id,
        "shot_id": shot_id,
        "variants": [_public_variant(item) for item in shot["view_variants"]],
    }
