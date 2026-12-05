"""Structured video rewrite and local repair requests.

This module adds a reviewable edit layer on top of the existing retake driver.
It stores only edit instructions and take/timeline provenance; the browser and
the existing video APIs remain responsible for media playback and generation.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock, generate_retake


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

EditScope = Literal["visual", "story", "environment", "style", "region"]


class EditRegion(BaseModel):
    """Normalized region of interest, with (0, 0) at the top-left."""

    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class VideoEditRequestInput(BaseModel):
    source_take_id: str = Field(min_length=1, max_length=128)
    scope: EditScope = "visual"
    instruction: str = Field(min_length=1, max_length=4000)
    start_seconds: float = Field(ge=0.0, le=86400.0)
    end_seconds: float = Field(gt=0.0, le=86400.0)
    model_id: str = Field(default="minimax_h3", min_length=1, max_length=128)
    seed: Optional[int] = None
    region: Optional[EditRegion] = None
    extra_params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_take_id", "model_id")
    @classmethod
    def clean_identifiers(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("video edit identifiers cannot contain a NUL byte")
        return value.strip()

    @field_validator("instruction")
    @classmethod
    def clean_instruction(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("video edit instruction cannot contain a NUL byte")
        return value.strip()


class EditDecisionRequest(BaseModel):
    replace_timeline: bool = True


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


def _timeline_path(project_id: str) -> Path:
    return _project_dir(project_id) / "timeline.json"


def _requests_path(project_id: str) -> Path:
    return _project_dir(project_id) / "video_edit_requests.json"


def _load_shots(project_id: str) -> list[dict]:
    path = _shots_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shots: {exc}") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="shots must contain a list")
    return [item for item in payload if isinstance(item, dict)]


def _load_timeline(project_id: str) -> dict:
    path = _timeline_path(project_id)
    if not path.exists():
        return {"projectId": project_id, "fps": 24, "videoTracks": [], "audioTracks": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read timeline: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="Timeline must contain an object")
    return payload


def _load_requests(project_id: str) -> list[dict]:
    path = _requests_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read video edit requests: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("requests"), list):
        payload = payload["requests"]
    return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []


def _atomic_write(path: Path, payload: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp.replace(path)


def _save_shots(project_id: str, shots: list[dict]) -> None:
    _atomic_write(_shots_path(project_id), shots)


def _save_timeline(project_id: str, timeline: dict) -> None:
    _atomic_write(_timeline_path(project_id), timeline)


def _save_requests(project_id: str, requests: list[dict]) -> None:
    _atomic_write(_requests_path(project_id), {"version": 1, "requests": requests})


def _find_shot(shots: list[dict], shot_id: str) -> Optional[dict]:
    return next((shot for shot in shots if shot.get("id") == shot_id), None)


def _find_request(requests: list[dict], request_id: str) -> Optional[dict]:
    return next((item for item in requests if item.get("id") == request_id), None)


def _find_take(shot: dict, take_id: str) -> Optional[dict]:
    return next((take for take in shot.get("video_takes", []) if take.get("id") == take_id), None)


def _safe_source_path(project_id: str, source_path: str) -> str:
    parsed = urlparse(source_path)
    if parsed.scheme in {"http", "https"}:
        return source_path
    prefix = f"/assets/{project_id}/"
    if not source_path.startswith(prefix) or ".." in Path(source_path).parts:
        raise HTTPException(status_code=422, detail="Video source must be inside the project assets")
    local = (VAULT_DIR / source_path[len("/assets/"):]).resolve()
    project_root = (VAULT_DIR / project_id).resolve()
    if project_root not in local.parents:
        raise HTTPException(status_code=422, detail="Video source must be inside the project assets")
    return source_path


def _take_summary(take: Optional[dict]) -> Optional[dict]:
    if not take:
        return None
    return {
        "id": take.get("id"),
        "path": take.get("path"),
        "selected": bool(take.get("selected")),
        "model_id": take.get("model_id"),
        "prompt": take.get("prompt"),
        "created_at": take.get("created_at"),
        "retake_of": take.get("retake_of"),
        "retake_range": take.get("retake_range"),
        "edit_request_id": take.get("edit_request_id"),
    }


def _effective_status(item: dict, shot: dict) -> str:
    status = item.get("status", "submitted")
    replacement_id = item.get("replacement_take_id")
    if status == "submitted" and replacement_id and _find_take(shot, replacement_id):
        return "completed"
    return status


def _public_request(item: dict, shot: dict) -> dict:
    result = dict(item)
    result["status"] = _effective_status(item, shot)
    result["source_take"] = _take_summary(_find_take(shot, item.get("source_take_id", "")))
    result["replacement_take"] = _take_summary(_find_take(shot, item.get("replacement_take_id", "")))
    result.pop("source_prompt", None)
    return result


def _scope_clause(scope: EditScope, region: Optional[EditRegion]) -> str:
    clauses = {
        "visual": "Change the requested visual action or appearance while preserving subject identity, camera, framing, timing, and continuity",
        "story": "Change only the requested action or narrative beat while preserving subject identity, camera, environment, style, and timing",
        "environment": "Change only the requested environment, background, or prop while preserving subject identity, action, camera, and timing",
        "style": "Change only the requested visual style, lighting, or color treatment while preserving subject identity, action, camera, environment, and timing",
        "region": "Change only the requested region and preserve all content outside it, subject identity, camera, timing, and continuity",
    }
    clause = clauses[scope]
    if scope == "region" and region:
        clause += f"; normalized region x={region.x:.4f}, y={region.y:.4f}, width={region.width:.4f}, height={region.height:.4f}"
    return clause


def _compile_prompt(source_take: dict, request: VideoEditRequestInput) -> str:
    base = (source_take.get("prompt") or "Preserve the original shot").strip()
    scope = _scope_clause(request.scope, request.region)
    return (
        f"{base}. {scope}. User edit instruction: {request.instruction}. "
        f"Generate only the segment from {request.start_seconds:.3f}s to {request.end_seconds:.3f}s and keep its start and end frames continuous with the original clip."
    )


def _replace_timeline_sources(
    timeline: dict,
    project_id: str,
    shot_id: str,
    source_take_id: str,
    source_path: str,
    replacement_take_id: str,
    replacement_path: str,
    restore: bool = False,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    source_ids = {shot_id, f"{shot_id}_{source_take_id}"}
    replacement_ids = {shot_id, f"{shot_id}_{replacement_take_id}"}
    match_ids = replacement_ids if restore else source_ids
    target_id = f"{shot_id}_{source_take_id}" if restore else f"{shot_id}_{replacement_take_id}"
    target_path = source_path if restore else replacement_path
    match_path = replacement_path if restore else source_path
    updated: list[str] = []
    preserved: dict[str, dict[str, Any]] = {}
    for track_key in ("videoTracks", "audioTracks"):
        for track in timeline.get(track_key, []):
            if not isinstance(track, dict):
                continue
            clips = track.get("clips", [])
            if not isinstance(clips, list):
                continue
            for clip in clips:
                if not isinstance(clip, dict) or clip.get("followShotTake") is False:
                    continue
                belongs = clip.get("sourceId") in match_ids or clip.get("sourceUrl") == match_path
                if not belongs:
                    continue
                clip_id = str(clip.get("id") or "")
                preserved[clip_id] = {
                    "startTime": clip.get("startTime"),
                    "trimInSeconds": clip.get("trimInSeconds"),
                    "trimOutSeconds": clip.get("trimOutSeconds"),
                    "groupId": clip.get("groupId"),
                }
                clip["sourceUrl"] = target_path
                clip["sourceId"] = target_id
                updated.append(clip_id)
    return updated, preserved


def _ensure_edit_request(requests: list[dict], request_id: str, shot_id: str) -> dict:
    item = _find_request(requests, request_id)
    if not item or item.get("shot_id") != shot_id:
        raise HTTPException(status_code=404, detail="Video edit request not found")
    return item


@router.post("/{project_id}/{shot_id}/edit-requests")
async def create_video_edit_request(project_id: str, shot_id: str, request: VideoEditRequestInput):
    _project_dir(project_id)
    if request.end_seconds <= request.start_seconds:
        raise HTTPException(status_code=422, detail="end_seconds must be greater than start_seconds")
    if request.scope == "region" and request.region is None:
        raise HTTPException(status_code=422, detail="region is required for a region edit")
    if request.region and (request.region.x + request.region.width > 1 or request.region.y + request.region.height > 1):
        raise HTTPException(status_code=422, detail="region must stay inside normalized frame bounds")

    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        source_take = _find_take(shot, request.source_take_id)
        if not source_take or not source_take.get("path"):
            raise HTTPException(status_code=404, detail="Source take not found")
        source_path = _safe_source_path(project_id, str(source_take["path"]))
        if shot.get("video_clip_path") != source_path or not source_take.get("selected"):
            raise HTTPException(status_code=409, detail="Select the source take before creating a video edit")

        now = datetime.utcnow().isoformat()
        edit_id = f"video_edit_{uuid.uuid4().hex[:10]}"
        item = {
            "id": edit_id,
            "project_id": project_id,
            "shot_id": shot_id,
            "source_take_id": request.source_take_id,
            "source_path": source_path,
            "scope": request.scope,
            "instruction": request.instruction,
            "start_seconds": request.start_seconds,
            "end_seconds": request.end_seconds,
            "model_id": request.model_id,
            "seed": request.seed,
            "region": request.region.model_dump() if request.region else None,
            "extra_params": request.extra_params,
            "compiled_prompt": _compile_prompt(source_take, request),
            "status": "submitting",
            "created_at": now,
            "updated_at": now,
        }
        requests = _load_requests(project_id)
        requests.append(item)
        _save_requests(project_id, requests)

    driver_params = dict(request.extra_params)
    driver_params.setdefault("edit_scope", request.scope)
    if request.region:
        driver_params.setdefault("edit_region", request.region.model_dump())
    try:
        response = await generate_retake(
            project_id=project_id,
            shot_id=shot_id,
            start_seconds=request.start_seconds,
            end_seconds=request.end_seconds,
            prompt=item["compiled_prompt"],
            model_id=request.model_id,
            seed=request.seed,
            extra_params=json.dumps(driver_params) if driver_params else None,
        )
    except HTTPException as exc:
        async with _vault_write_lock():
            requests = _load_requests(project_id)
            saved = _find_request(requests, edit_id)
            if saved:
                saved.update({"status": "failed", "error": str(exc.detail), "updated_at": datetime.utcnow().isoformat()})
                _save_requests(project_id, requests)
        raise
    except Exception as exc:
        async with _vault_write_lock():
            requests = _load_requests(project_id)
            saved = _find_request(requests, edit_id)
            if saved:
                saved.update({"status": "failed", "error": str(exc), "updated_at": datetime.utcnow().isoformat()})
                _save_requests(project_id, requests)
        raise HTTPException(status_code=502, detail=f"Could not submit video edit: {exc}") from exc

    job_id = response.get("job_id") if isinstance(response, dict) else None
    replacement_take_id = response.get("take_id") if isinstance(response, dict) else None
    response_status = response.get("status") if isinstance(response, dict) else None
    async with _vault_write_lock():
        requests = _load_requests(project_id)
        saved = _find_request(requests, edit_id)
        if saved:
            saved.update({
                "job_id": job_id,
                "replacement_take_id": replacement_take_id,
                "status": "failed" if response_status == "failed" else "submitted",
                "error": response.get("error_message") if isinstance(response, dict) else None,
                "updated_at": datetime.utcnow().isoformat(),
            })
            _save_requests(project_id, requests)
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot or not saved:
            raise HTTPException(status_code=500, detail="Video edit request disappeared while submitting")
        if response_status == "failed":
            raise HTTPException(status_code=502, detail=saved.get("error") or "Video edit generation failed")
        return _public_request(saved, shot) | {"generation": response}


@router.get("/{project_id}/{shot_id}/edit-requests")
async def list_video_edit_requests(project_id: str, shot_id: str):
    _project_dir(project_id)
    shots = _load_shots(project_id)
    shot = _find_shot(shots, shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    requests = [
        _public_request(item, shot)
        for item in _load_requests(project_id)
        if item.get("shot_id") == shot_id
    ]
    requests.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return {"project_id": project_id, "shot_id": shot_id, "requests": requests}


@router.post("/{project_id}/{shot_id}/edit-requests/{request_id}/accept")
async def accept_video_edit_request(project_id: str, shot_id: str, request_id: str, request: EditDecisionRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_edit_request(requests, request_id, shot_id)
        replacement = _find_take(shot, item.get("replacement_take_id", ""))
        if not replacement or not replacement.get("path"):
            raise HTTPException(status_code=409, detail="Replacement take is not ready")
        status = _effective_status(item, shot)
        if status not in {"completed", "accepted"}:
            raise HTTPException(status_code=409, detail=f"Cannot accept edit in status {status}")
        source = _find_take(shot, item.get("source_take_id", ""))
        source_path = item.get("source_path") or (source or {}).get("path")
        if not source_path:
            raise HTTPException(status_code=409, detail="Source take is no longer available")
        replacement_path = str(replacement["path"])
        timeline = _load_timeline(project_id)
        updated_ids: list[str] = []
        preserved: dict[str, dict[str, Any]] = {}
        if request.replace_timeline:
            updated_ids, preserved = _replace_timeline_sources(
                timeline, project_id, shot_id, str(item["source_take_id"]), str(source_path),
                str(item["replacement_take_id"]), replacement_path,
            )
            _save_timeline(project_id, timeline)

        for take in shot.get("video_takes", []):
            take["selected"] = take.get("id") == replacement.get("id")
        replacement["edit_request_id"] = request_id
        replacement["edit_source_take_id"] = item.get("source_take_id")
        shot["video_clip_path"] = replacement_path
        shot["status"] = "video_generated"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

        now = datetime.utcnow().isoformat()
        item.update({
            "status": "accepted",
            "accepted_at": item.get("accepted_at") or now,
            "updated_at": now,
            "timeline_clip_ids": updated_ids,
            "replace_timeline": request.replace_timeline,
        })
        _save_requests(project_id, requests)
        return _public_request(item, shot) | {
            "timeline": {"updated_clip_ids": updated_ids, "preserved_clip_fields": preserved},
            "source_relation": {
                "source_take_id": item.get("source_take_id"),
                "replacement_take_id": item.get("replacement_take_id"),
                "source_path": source_path,
                "replacement_path": replacement_path,
                "edit_range": [item.get("start_seconds"), item.get("end_seconds")],
            },
        }


@router.post("/{project_id}/{shot_id}/edit-requests/{request_id}/reject")
async def reject_video_edit_request(project_id: str, shot_id: str, request_id: str):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_edit_request(requests, request_id, shot_id)
        if _effective_status(item, shot) == "accepted":
            raise HTTPException(status_code=409, detail="Accepted edits must be rolled back instead")
        item.update({"status": "rejected", "rejected_at": datetime.utcnow().isoformat(), "updated_at": datetime.utcnow().isoformat()})
        _save_requests(project_id, requests)
        return _public_request(item, shot)


@router.post("/{project_id}/{shot_id}/edit-requests/{request_id}/rollback")
async def rollback_video_edit_request(project_id: str, shot_id: str, request_id: str):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_edit_request(requests, request_id, shot_id)
        if item.get("status") != "accepted":
            raise HTTPException(status_code=409, detail="Only an accepted edit can be rolled back")
        source = _find_take(shot, item.get("source_take_id", ""))
        replacement = _find_take(shot, item.get("replacement_take_id", ""))
        source_path = item.get("source_path") or (source or {}).get("path")
        replacement_path = (replacement or {}).get("path")
        if not source_path or not replacement_path:
            raise HTTPException(status_code=409, detail="Source and replacement takes are required for rollback")

        timeline = _load_timeline(project_id)
        updated_ids: list[str] = []
        preserved: dict[str, dict[str, Any]] = {}
        if item.get("replace_timeline", True):
            updated_ids, preserved = _replace_timeline_sources(
                timeline, project_id, shot_id, str(item["source_take_id"]), str(source_path),
                str(item["replacement_take_id"]), str(replacement_path), restore=True,
            )
            _save_timeline(project_id, timeline)
        for take in shot.get("video_takes", []):
            take["selected"] = take.get("id") == item.get("source_take_id")
        shot["video_clip_path"] = source_path
        shot["status"] = "video_generated"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

        now = datetime.utcnow().isoformat()
        item.update({"status": "rolled_back", "rolled_back_at": now, "updated_at": now, "rollback_timeline_clip_ids": updated_ids})
        _save_requests(project_id, requests)
        return _public_request(item, shot) | {
            "timeline": {"updated_clip_ids": updated_ids, "preserved_clip_fields": preserved},
            "source_relation": {
                "source_take_id": item.get("source_take_id"),
                "replacement_take_id": item.get("replacement_take_id"),
                "source_path": source_path,
                "replacement_path": replacement_path,
            },
        }
