"""Previewable frame cleanup requests with versioned accept/rollback.

The cleanup layer uses the existing image driver contract and keeps the current
shot frame untouched until the user explicitly accepts a generated preview.
It stores structured parameters and timeline provenance, but never decodes or
inspects the user's image content in the API layer.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock
from core.drivers import get_image_driver
from core.drivers.base import GenerationStatus, ImageGenerationRequest


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

CleanupKind = Literal["subtitle", "watermark", "object", "blemish", "custom"]


class CleanupRegion(BaseModel):
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class FrameCleanupRequestInput(BaseModel):
    kind: CleanupKind = "subtitle"
    instruction: str = Field(default="", max_length=4000)
    auto_detect: bool = True
    region: Optional[CleanupRegion] = None
    model_id: str = Field(default="qwen_image_edit", min_length=1, max_length=128)
    source_frame_path: Optional[str] = Field(default=None, max_length=2048)
    source_frame_version: Optional[int] = Field(default=None, ge=1)
    negative_prompt: Optional[str] = Field(default=None, max_length=2000)
    width: Optional[int] = Field(default=None, ge=256, le=4096)
    height: Optional[int] = Field(default=None, ge=256, le=4096)
    seed: Optional[int] = Field(default=None, ge=0)
    denoise: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    extra_params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("instruction", "model_id", "source_frame_path", "negative_prompt")
    @classmethod
    def clean_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("cleanup fields cannot contain a NUL byte")
        return value.strip() if value is not None else None


class RegisterCleanupPreviewRequest(BaseModel):
    preview_path: str = Field(min_length=1, max_length=2048)

    @field_validator("preview_path")
    @classmethod
    def clean_preview_path(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("preview path cannot contain a NUL byte")
        return value.strip()


class CleanupDecisionRequest(BaseModel):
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


def _requests_path(project_id: str) -> Path:
    return _project_dir(project_id) / "frame_cleanup_requests.json"


def _timeline_path(project_id: str) -> Path:
    return _project_dir(project_id) / "timeline.json"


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


def _load_requests(project_id: str) -> list[dict]:
    path = _requests_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read frame cleanup requests: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("requests"), list):
        payload = payload["requests"]
    return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []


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


def _atomic_write(path: Path, payload: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp.replace(path)


def _save_shots(project_id: str, shots: list[dict]) -> None:
    _atomic_write(_shots_path(project_id), shots)


def _save_requests(project_id: str, requests: list[dict]) -> None:
    _atomic_write(_requests_path(project_id), {"version": 1, "requests": requests})


def _save_timeline(project_id: str, timeline: dict) -> None:
    _atomic_write(_timeline_path(project_id), timeline)


def _find_shot(shots: list[dict], shot_id: str) -> Optional[dict]:
    return next((shot for shot in shots if shot.get("id") == shot_id), None)


def _find_request(requests: list[dict], request_id: str) -> Optional[dict]:
    return next((item for item in requests if item.get("id") == request_id), None)


def _safe_project_path(project_id: str, source_path: str, require_file: bool = False) -> str:
    parsed = urlparse(source_path)
    if parsed.scheme in {"http", "https"}:
        if require_file:
            raise HTTPException(status_code=422, detail="Cleanup previews must be saved inside the project assets")
        return source_path
    prefix = f"/assets/{project_id}/"
    if not source_path.startswith(prefix) or ".." in Path(source_path).parts:
        raise HTTPException(status_code=422, detail="Frame path must be inside the project assets")
    local = (VAULT_DIR / source_path[len("/assets/"):]).resolve()
    project_root = (VAULT_DIR / project_id).resolve()
    if project_root not in local.parents:
        raise HTTPException(status_code=422, detail="Frame path must be inside the project assets")
    if require_file and not local.is_file():
        raise HTTPException(status_code=404, detail="Cleanup preview file not found")
    return source_path


def _current_frame_version(shot: dict) -> int:
    recipe_params = (shot.get("generation_recipe") or {}).get("params") or {}
    try:
        return int(shot.get("frame_revision") or recipe_params.get("frame_revision") or 1)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Shot frame revision is invalid") from exc


def _scope_prompt(request: FrameCleanupRequestInput) -> str:
    labels = {
        "subtitle": "visible subtitles, captions, or burned-in text",
        "watermark": "watermarks, logos, or corner marks",
        "object": "the unwanted object or prop",
        "blemish": "the specified visual blemish",
        "custom": "the user-specified unwanted content",
    }
    target = labels[request.kind]
    if request.auto_detect:
        location = f"Automatically locate {target} in the frame"
    elif request.region:
        location = f"Work only inside normalized region x={request.region.x:.4f}, y={request.region.y:.4f}, width={request.region.width:.4f}, height={request.region.height:.4f}"
    else:
        location = f"Work only on {target} described by the instruction"
    details = request.instruction.strip() or f"Remove {target} cleanly"
    if request.region and request.auto_detect:
        location += f" and limit detection to normalized region x={request.region.x:.4f}, y={request.region.y:.4f}, width={request.region.width:.4f}, height={request.region.height:.4f}"
    return (
        f"{location}. {details}. Preserve the subject identity, pose, clothing, background, camera composition, lighting, texture and all unaffected pixels. "
        "Fill the cleaned area naturally and do not add new text, logos, objects or artifacts."
    )


def _public_request(item: dict) -> dict:
    return dict(item)


def _ensure_request(requests: list[dict], request_id: str, shot_id: str) -> dict:
    item = _find_request(requests, request_id)
    if not item or item.get("shot_id") != shot_id:
        raise HTTPException(status_code=404, detail="Frame cleanup request not found")
    return item


def _response_status(response: Any) -> str:
    status = getattr(response, "status", None)
    if isinstance(status, GenerationStatus):
        return status.value
    return str(status or "processing")


def _response_data(response: Any) -> dict:
    if hasattr(response, "model_dump"):
        return response.model_dump()
    return dict(response) if isinstance(response, dict) else {}


def _timeline_frame_replacements(
    timeline: dict,
    shot_id: str,
    source_path: str,
    source_version: int,
    preview_path: str,
    accepted_version: int,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    source_ids = {f"storyboard:{shot_id}", shot_id, f"storyboard:{shot_id}:v{source_version}"}
    replacement_id = f"storyboard:{shot_id}:v{accepted_version}"
    updated: list[str] = []
    changes: dict[str, dict[str, Any]] = {}
    for track_key in ("videoTracks", "audioTracks"):
        for track in timeline.get(track_key, []):
            if not isinstance(track, dict):
                continue
            clips = track.get("clips", [])
            if not isinstance(clips, list):
                continue
            for clip in clips:
                if not isinstance(clip, dict) or clip.get("followShotFrame") is False:
                    continue
                if clip.get("sourceUrl") != source_path and clip.get("sourceId") not in source_ids:
                    continue
                clip_id = str(clip.get("id") or "")
                before = {"sourceUrl": clip.get("sourceUrl"), "sourceId": clip.get("sourceId")}
                clip["sourceUrl"] = preview_path
                clip["sourceId"] = replacement_id
                clip["frameVersion"] = accepted_version
                changes[clip_id] = {"before": before, "after": {"sourceUrl": preview_path, "sourceId": replacement_id, "frameVersion": accepted_version}}
                updated.append(clip_id)
    return updated, changes


def _rollback_timeline_frame_replacements(timeline: dict, changes: dict[str, dict[str, Any]]) -> list[str]:
    updated: list[str] = []
    for track_key in ("videoTracks", "audioTracks"):
        for track in timeline.get(track_key, []):
            if not isinstance(track, dict):
                continue
            for clip in track.get("clips", []) if isinstance(track.get("clips", []), list) else []:
                if not isinstance(clip, dict):
                    continue
                clip_id = str(clip.get("id") or "")
                change = changes.get(clip_id)
                if not change:
                    continue
                after = change.get("after") or {}
                if clip.get("sourceUrl") != after.get("sourceUrl") or clip.get("sourceId") != after.get("sourceId"):
                    raise HTTPException(status_code=409, detail=f"Timeline clip {clip_id} changed after cleanup acceptance")
                before = change.get("before") or {}
                clip["sourceUrl"] = before.get("sourceUrl")
                clip["sourceId"] = before.get("sourceId")
                if before.get("frameVersion") is None:
                    clip.pop("frameVersion", None)
                else:
                    clip["frameVersion"] = before["frameVersion"]
                updated.append(clip_id)
    return updated


@router.post("/{project_id}/{shot_id}/cleanup-requests")
async def create_frame_cleanup_request(project_id: str, shot_id: str, request: FrameCleanupRequestInput):
    _project_dir(project_id)
    if request.kind == "custom" and not request.instruction.strip():
        raise HTTPException(status_code=422, detail="Custom cleanup requires an instruction")
    if request.region and (request.region.x + request.region.width > 1 or request.region.y + request.region.height > 1):
        raise HTTPException(status_code=422, detail="Cleanup region must stay inside normalized frame bounds")

    driver = get_image_driver(request.model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown image model: {request.model_id}")

    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        source_path = request.source_frame_path or shot.get("frame_image_path")
        if not source_path:
            raise HTTPException(status_code=400, detail="Frame cleanup requires a current storyboard frame")
        if shot.get("frame_image_path") != source_path:
            raise HTTPException(status_code=409, detail="Source frame is no longer the current shot frame")
        _safe_project_path(project_id, str(source_path))
        source_version = _current_frame_version(shot)
        if request.source_frame_version is not None and request.source_frame_version != source_version:
            raise HTTPException(status_code=409, detail="Shot frame changed; refresh before creating cleanup")
        params = (shot.get("generation_recipe") or {}).get("params") or {}
        cleanup_id = f"frame_cleanup_{uuid.uuid4().hex[:10]}"
        now = datetime.utcnow().isoformat()
        item = {
            "id": cleanup_id,
            "project_id": project_id,
            "shot_id": shot_id,
            "kind": request.kind,
            "instruction": request.instruction,
            "auto_detect": request.auto_detect,
            "region": request.region.model_dump() if request.region else None,
            "model_id": request.model_id,
            "source_frame_path": source_path,
            "source_frame_version": source_version,
            "negative_prompt": request.negative_prompt,
            "width": request.width or params.get("width") or 1024,
            "height": request.height or params.get("height") or 1024,
            "seed": request.seed,
            "denoise": request.denoise,
            "extra_params": request.extra_params,
            "compiled_prompt": _scope_prompt(request),
            "status": "submitting",
            "created_at": now,
            "updated_at": now,
        }
        requests = _load_requests(project_id)
        requests.append(item)
        _save_requests(project_id, requests)

    driver_params = dict(request.extra_params)
    driver_params.update({"cleanup_kind": request.kind, "cleanup_auto_detect": request.auto_detect})
    if request.region:
        driver_params["cleanup_region"] = request.region.model_dump()
    try:
        response = await driver.generate(ImageGenerationRequest(
            prompt=item["compiled_prompt"],
            negative_prompt=request.negative_prompt,
            width=item["width"],
            height=item["height"],
            seed=request.seed,
            reference_image_paths=[str(item["source_frame_path"])],
            denoise_strength=request.denoise,
            extra_params=driver_params,
        ))
    except Exception as exc:
        async with _vault_write_lock():
            requests = _load_requests(project_id)
            saved = _find_request(requests, cleanup_id)
            if saved:
                saved.update({"status": "failed", "error": str(exc), "updated_at": datetime.utcnow().isoformat()})
                _save_requests(project_id, requests)
        raise HTTPException(status_code=502, detail=f"Could not submit frame cleanup: {exc}") from exc

    response_payload = _response_data(response)
    status = _response_status(response)
    async with _vault_write_lock():
        requests = _load_requests(project_id)
        saved = _find_request(requests, cleanup_id)
        if not saved:
            raise HTTPException(status_code=500, detail="Frame cleanup request disappeared while submitting")
        output_paths = response_payload.get("image_urls") or response_payload.get("image_paths") or []
        saved.update({
            "job_id": response_payload.get("job_id"),
            "status": "failed" if status == GenerationStatus.FAILED.value else "submitted",
            "output_paths": output_paths,
            "error": response_payload.get("error_message"),
            "updated_at": datetime.utcnow().isoformat(),
        })
        _save_requests(project_id, requests)
        return {"request": _public_request(saved), "generation": response_payload}


@router.get("/{project_id}/{shot_id}/cleanup-requests")
async def list_frame_cleanup_requests(project_id: str, shot_id: str):
    _project_dir(project_id)
    shot = _find_shot(_load_shots(project_id), shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    requests = [item for item in _load_requests(project_id) if item.get("shot_id") == shot_id]
    requests.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return {"project_id": project_id, "shot_id": shot_id, "requests": [_public_request(item) for item in requests]}


@router.get("/{project_id}/{shot_id}/cleanup-requests/{request_id}")
async def get_frame_cleanup_request(project_id: str, shot_id: str, request_id: str):
    _project_dir(project_id)
    shot = _find_shot(_load_shots(project_id), shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    async with _vault_write_lock():
        requests = _load_requests(project_id)
        item = _ensure_request(requests, request_id, shot_id)
        if item.get("status") not in {"submitted", "submitting"} or not item.get("job_id"):
            return {"request": _public_request(item), "generation": None}
        driver = get_image_driver(item.get("model_id", "qwen_image_edit"))
        if not driver:
            raise HTTPException(status_code=400, detail=f"Unknown image model: {item.get('model_id')}")
        response = await driver.check_status(item["job_id"])
        response_payload = _response_data(response)
        status = _response_status(response)
        item["status"] = "completed" if status == GenerationStatus.COMPLETED.value else "failed" if status == GenerationStatus.FAILED.value else "submitted"
        item["output_paths"] = response_payload.get("image_urls") or response_payload.get("image_paths") or item.get("output_paths", [])
        item["error"] = response_payload.get("error_message")
        item["updated_at"] = datetime.utcnow().isoformat()
        if item["status"] == "completed":
            item["completed_at"] = item.get("completed_at") or item["updated_at"]
        _save_requests(project_id, requests)
        return {"request": _public_request(item), "generation": response_payload}


@router.post("/{project_id}/{shot_id}/cleanup-requests/{request_id}/preview")
async def register_frame_cleanup_preview(project_id: str, shot_id: str, request_id: str, request: RegisterCleanupPreviewRequest):
    _project_dir(project_id)
    _safe_project_path(project_id, request.preview_path, require_file=True)
    async with _vault_write_lock():
        shot = _find_shot(_load_shots(project_id), shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_request(requests, request_id, shot_id)
        if item.get("status") not in {"completed", "preview_ready"}:
            raise HTTPException(status_code=409, detail="Cleanup generation is not complete")
        item.update({"preview_path": request.preview_path, "status": "preview_ready", "preview_registered_at": datetime.utcnow().isoformat(), "updated_at": datetime.utcnow().isoformat()})
        _save_requests(project_id, requests)
        return _public_request(item)


@router.post("/{project_id}/{shot_id}/cleanup-requests/{request_id}/accept")
async def accept_frame_cleanup_request(project_id: str, shot_id: str, request_id: str, request: CleanupDecisionRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_request(requests, request_id, shot_id)
        if item.get("status") not in {"completed", "preview_ready", "accepted"}:
            raise HTTPException(status_code=409, detail=f"Cannot accept cleanup in status {item.get('status')}")
        preview_path = item.get("preview_path") or ((item.get("output_paths") or [None])[0])
        if not preview_path:
            raise HTTPException(status_code=409, detail="Register a saved cleanup preview before accepting")
        _safe_project_path(project_id, preview_path, require_file=True)
        source_path = item.get("source_frame_path")
        source_version = int(item.get("source_frame_version") or 1)
        current_version = _current_frame_version(shot)
        if shot.get("frame_image_path") != source_path or current_version != source_version:
            raise HTTPException(status_code=409, detail="Shot frame changed; refresh and create a new cleanup request")

        versions = list(shot.get("frame_versions") or [])
        if not versions and source_path:
            versions.append({"version": source_version, "image_path": source_path, "source": "legacy", "active": False})
        next_version = max([source_version, *[int(v.get("version", 0)) for v in versions if isinstance(v, dict)]]) + 1
        for version in versions:
            if isinstance(version, dict):
                version["active"] = False
        versions.append({
            "version": next_version,
            "image_path": preview_path,
            "source": "frame_cleanup",
            "request_id": request_id,
            "kind": item.get("kind"),
            "region": item.get("region"),
            "model_id": item.get("model_id"),
            "prompt": item.get("compiled_prompt"),
            "created_at": datetime.utcnow().isoformat(),
            "active": True,
        })

        timeline_changes: dict[str, dict[str, Any]] = {}
        timeline_path = _timeline_path(project_id)
        timeline = _load_timeline(project_id)
        updated_clip_ids: list[str] = []
        if request.replace_timeline and timeline_path.exists():
            updated_clip_ids, timeline_changes = _timeline_frame_replacements(
                timeline, shot_id, str(source_path), source_version, str(preview_path), next_version,
            )
            _save_timeline(project_id, timeline)

        previous_recipe = shot.get("generation_recipe") or {}
        recipe = dict(previous_recipe)
        params = dict(recipe.get("params") or {})
        params["frame_revision"] = next_version
        params["cleanup"] = {
            "request_id": request_id,
            "kind": item.get("kind"),
            "auto_detect": item.get("auto_detect"),
            "region": item.get("region"),
            "source_frame_path": source_path,
            "source_frame_version": source_version,
            "preview_path": preview_path,
            "model_id": item.get("model_id"),
            "prompt": item.get("compiled_prompt"),
        }
        recipe["params"] = params
        shot["generation_recipe"] = recipe
        shot["frame_versions"] = versions
        shot["frame_image_path"] = preview_path
        shot["frame_revision"] = next_version
        shot["status"] = "frame_generated"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

        now = datetime.utcnow().isoformat()
        item.update({
            "status": "accepted",
            "preview_path": preview_path,
            "accepted_at": item.get("accepted_at") or now,
            "accepted_frame_version": next_version,
            "previous_frame_path": source_path,
            "previous_frame_version": source_version,
            "replace_timeline": request.replace_timeline,
            "timeline_clip_ids": updated_clip_ids,
            "timeline_changes": timeline_changes,
            "updated_at": now,
        })
        _save_requests(project_id, requests)
        return _public_request(item) | {"timeline": {"updated_clip_ids": updated_clip_ids, "changes": timeline_changes}}


@router.post("/{project_id}/{shot_id}/cleanup-requests/{request_id}/reject")
async def reject_frame_cleanup_request(project_id: str, shot_id: str, request_id: str):
    _project_dir(project_id)
    async with _vault_write_lock():
        shot = _find_shot(_load_shots(project_id), shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_request(requests, request_id, shot_id)
        if item.get("status") == "accepted":
            raise HTTPException(status_code=409, detail="Accepted cleanups must be rolled back instead")
        item.update({"status": "rejected", "rejected_at": datetime.utcnow().isoformat(), "updated_at": datetime.utcnow().isoformat()})
        _save_requests(project_id, requests)
        return _public_request(item)


@router.post("/{project_id}/{shot_id}/cleanup-requests/{request_id}/rollback")
async def rollback_frame_cleanup_request(project_id: str, shot_id: str, request_id: str):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        requests = _load_requests(project_id)
        item = _ensure_request(requests, request_id, shot_id)
        if item.get("status") != "accepted":
            raise HTTPException(status_code=409, detail="Only an accepted cleanup can be rolled back")
        if shot.get("frame_image_path") != item.get("preview_path") or _current_frame_version(shot) != int(item.get("accepted_frame_version") or 0):
            raise HTTPException(status_code=409, detail="Shot frame changed after cleanup acceptance")
        previous_path = item.get("previous_frame_path")
        previous_version = int(item.get("previous_frame_version") or 1)
        if not previous_path:
            raise HTTPException(status_code=409, detail="Original frame version is missing")

        timeline_changes = item.get("timeline_changes") or {}
        timeline_path = _timeline_path(project_id)
        timeline = _load_timeline(project_id)
        updated_clip_ids: list[str] = []
        if item.get("replace_timeline", True) and timeline_path.exists():
            updated_clip_ids = _rollback_timeline_frame_replacements(timeline, timeline_changes)
            _save_timeline(project_id, timeline)

        versions = list(shot.get("frame_versions") or [])
        for version in versions:
            if isinstance(version, dict):
                version["active"] = version.get("image_path") == previous_path and int(version.get("version", -1)) == previous_version
        if not any(isinstance(version, dict) and version.get("active") for version in versions):
            versions.append({"version": previous_version, "image_path": previous_path, "source": "rollback", "active": True, "created_at": datetime.utcnow().isoformat()})
        recipe = dict(shot.get("generation_recipe") or {})
        params = dict(recipe.get("params") or {})
        params["frame_revision"] = previous_version
        params["cleanup_rollback_request_id"] = request_id
        recipe["params"] = params
        shot["generation_recipe"] = recipe
        shot["frame_versions"] = versions
        shot["frame_image_path"] = previous_path
        shot["frame_revision"] = previous_version
        shot["status"] = "frame_generated"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

        now = datetime.utcnow().isoformat()
        item.update({"status": "rolled_back", "rolled_back_at": now, "rollback_timeline_clip_ids": updated_clip_ids, "updated_at": now})
        _save_requests(project_id, requests)
        return _public_request(item) | {"timeline": {"updated_clip_ids": updated_clip_ids}}
