"""Editable storyboard rows and stable per-shot review metadata.

The regular shot document remains the source of truth for generated assets and
generation recipes.  This router adds the table-oriented editing surface used
by the workbench without replacing those result fields.  Review metadata is
keyed by the immutable shot id, so reordering rows cannot move a review mark
to another shot.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock
from core.schemas.shot import ShotType


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

ShotRowColor = Literal["none", "red", "amber", "green", "blue", "purple"]
ShotReviewStatus = Literal["unreviewed", "in_review", "approved", "needs_changes", "rejected"]


class ShotRowBulkUpdateRequest(BaseModel):
    shot_ids: List[str] = Field(min_length=1, max_length=500)
    shot_type: Optional[ShotType] = None
    duration_seconds: Optional[float] = Field(default=None, ge=1.0, le=30.0)
    prompt: Optional[str] = Field(default=None, max_length=4000)
    color: Optional[ShotRowColor] = None
    review_status: Optional[ShotReviewStatus] = None

    @field_validator("shot_ids")
    @classmethod
    def validate_shot_ids(cls, value: List[str]) -> List[str]:
        if len(set(value)) != len(value):
            raise ValueError("shot_ids must not contain duplicates")
        if any(not item or "/" in item or "\\" in item for item in value):
            raise ValueError("shot_ids must contain safe non-empty ids")
        return value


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


def _metadata_path(project_id: str) -> Path:
    return _project_dir(project_id) / "shot_row_meta.json"


def _load_shots(project_id: str) -> List[dict]:
    path = _shots_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shots: {exc}") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="shots.json must contain a list")
    return payload


def _save_shots(project_id: str, shots: List[dict]) -> None:
    path = _shots_path(project_id)
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps(shots, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp_path.replace(path)


def _load_metadata(project_id: str) -> Dict[str, dict]:
    path = _metadata_path(project_id)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shot row metadata: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("shots"), dict):
        return payload["shots"]
    return {}


def _save_metadata(project_id: str, metadata: Dict[str, dict]) -> None:
    path = _metadata_path(project_id)
    temp_path = path.with_suffix(".json.tmp")
    payload = {"version": 1, "shots": metadata}
    temp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp_path.replace(path)


def _source_hash(shot: dict) -> str:
    source = {
        "name": shot.get("name", ""),
        "description": shot.get("description", ""),
        "shot_type": shot.get("shot_type", ""),
        "planned_video_duration_seconds": shot.get("planned_video_duration_seconds"),
        "generation_recipe": shot.get("generation_recipe"),
    }
    encoded = json.dumps(source, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _metadata_for_shot(metadata: Dict[str, dict], shot: dict) -> dict:
    existing = metadata.get(shot.get("id"), {})
    if not isinstance(existing, dict):
        existing = {}
    try:
        source_version = max(1, int(existing.get("source_version", 1)))
    except (TypeError, ValueError):
        source_version = 1
    color = existing.get("color", "none")
    if color not in {"none", "red", "amber", "green", "blue", "purple"}:
        color = "none"
    review_status = existing.get("review_status", "unreviewed")
    if review_status not in {"unreviewed", "in_review", "approved", "needs_changes", "rejected"}:
        review_status = "unreviewed"
    return {
        "color": color,
        "review_status": review_status,
        "source_version": source_version,
        "source_hash": existing.get("source_hash") or _source_hash(shot),
        "source_updated_at": existing.get("source_updated_at"),
    }


def _prompt_for_shot(shot: dict) -> str:
    recipe = shot.get("generation_recipe")
    if isinstance(recipe, dict):
        params = recipe.get("params")
        if isinstance(params, dict) and isinstance(params.get("user_prompt"), str):
            return params["user_prompt"]
    return shot.get("description") or ""


def _rows(project_id: str, shots: List[dict], metadata: Dict[str, dict]) -> List[dict]:
    ordered = sorted(shots, key=lambda item: (item.get("sequence_order", 0), item.get("id", "")))
    return [
        {
            "shot": shot,
            "prompt": _prompt_for_shot(shot),
            **_metadata_for_shot(metadata, shot),
        }
        for shot in ordered
    ]


def _fields_set(request: ShotRowBulkUpdateRequest) -> set[str]:
    fields_set = getattr(request, "model_fields_set", None)
    if fields_set is None:
        fields_set = getattr(request, "__fields_set__", set())
    return set(fields_set)


@router.get("/{project_id}")
async def get_shot_rows(project_id: str):
    _project_dir(project_id)
    return {
        "project_id": project_id,
        "rows": _rows(project_id, _load_shots(project_id), _load_metadata(project_id)),
    }


@router.put("/{project_id}/bulk")
async def bulk_update_shot_rows(project_id: str, request: ShotRowBulkUpdateRequest):
    _project_dir(project_id)
    fields = _fields_set(request)
    editable_fields = {"shot_type", "duration_seconds", "prompt", "color", "review_status"}
    if not fields.intersection(editable_fields):
        raise HTTPException(status_code=422, detail="At least one editable field is required")

    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot_map = {shot.get("id"): shot for shot in shots}
        missing = [shot_id for shot_id in request.shot_ids if shot_id not in shot_map]
        if missing:
            raise HTTPException(status_code=422, detail={"missing_shot_ids": missing})
        metadata = _load_metadata(project_id)
        now = datetime.utcnow().isoformat()
        source_changed = bool(fields.intersection({"shot_type", "duration_seconds", "prompt"}))

        for shot_id in request.shot_ids:
            shot = shot_map[shot_id]
            row_meta = _metadata_for_shot(metadata, shot)
            if "shot_type" in fields and request.shot_type is not None:
                shot["shot_type"] = request.shot_type.value
            if "duration_seconds" in fields and request.duration_seconds is not None:
                shot["planned_video_duration_seconds"] = request.duration_seconds
            if "prompt" in fields and request.prompt is not None:
                prompt = request.prompt
                shot["description"] = prompt
                recipe = dict(shot.get("generation_recipe") or {})
                params = dict(recipe.get("params") or {})
                params["user_prompt"] = prompt
                recipe["params"] = params
                recipe["resolved_prompt"] = prompt
                shot["generation_recipe"] = recipe
            if "color" in fields and request.color is not None:
                row_meta["color"] = request.color
            if "review_status" in fields and request.review_status is not None:
                row_meta["review_status"] = request.review_status
            if source_changed:
                row_meta["source_version"] = int(row_meta.get("source_version", 1)) + 1
                row_meta["source_hash"] = _source_hash(shot)
                row_meta["source_updated_at"] = now
            metadata[shot_id] = row_meta
            shot["updated_at"] = now

        _save_shots(project_id, shots)
        _save_metadata(project_id, metadata)
        return {"project_id": project_id, "rows": _rows(project_id, shots, metadata)}
