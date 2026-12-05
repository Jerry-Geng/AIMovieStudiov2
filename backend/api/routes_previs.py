"""
Previs Routes - Persistence for the 3D Camera Keyframing & Motion Previs stage.

The previs scene (proxies, camera channels, proxy keyframes, timeline settings)
is stored as a single JSON document per project in the Vault:

    assets/<project_id>/previs/scene.json

This is intentionally separate from scenes.json / shots.json — previs is
authoring state for the camera-blocking stage, not a production entity.

The document schema is owned + versioned by the frontend store
(usePrevisStore.serialize / hydrate); the backend only stores it.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock

router = APIRouter()

VAULT_DIR = Path(__file__).parent.parent / "assets"

# Guard against a corrupted / hostile payload blowing up the frontend.
MAX_SCENE_BYTES = 5 * 1024 * 1024  # 5 MB


class PrevisApplyRequest(BaseModel):
    """A saved previs scene plus the shot it should drive."""

    shot_id: str = Field(min_length=1, max_length=128)
    scene: Dict[str, Any]
    motion_reference_path: Optional[str] = Field(default=None, max_length=2048)

    @field_validator("shot_id", "motion_reference_path")
    @classmethod
    def reject_unsafe_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("previs binding fields cannot contain a NUL byte")
        return value.strip() if value is not None else None


def _scene_path(project_id: str) -> Path:
    return VAULT_DIR / project_id / "previs" / "scene.json"


def _validate_component(value: str, label: str) -> None:
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {label}")


def _validate_motion_reference(path: Optional[str], project_id: str) -> Optional[str]:
    if not path:
        return None
    normalized = path.replace("\\", "/")
    if any(part == ".." for part in normalized.split("/")):
        raise HTTPException(status_code=422, detail="motion_reference_path cannot contain parent traversal")
    if normalized.startswith("/assets/"):
        prefix = f"/assets/{project_id}/"
        if not normalized.startswith(prefix):
            raise HTTPException(status_code=422, detail="motion_reference_path must belong to this project")
        return normalized
    parsed = urlparse(normalized)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return normalized
    raise HTTPException(status_code=422, detail="motion_reference_path must be a project asset or http(s) URL")


def _shots_path(project_id: str) -> Path:
    return VAULT_DIR / project_id / "shots.json"


def _load_project_shots(project_id: str) -> List[dict]:
    path = _shots_path(project_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read shots: {exc}")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read shots: {exc}")


def _save_project_shots(project_id: str, shots: List[dict]) -> None:
    path = _shots_path(project_id)
    temporary = path.with_name(f"{path.name}.codex-tmp")
    temporary.write_text(json.dumps(shots, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temporary.replace(path)


def _build_previs_snapshot(scene: Dict[str, Any], motion_reference_path: Optional[str]) -> Dict[str, Any]:
    # Keep the shot recipe focused on generation-relevant authoring state while
    # preserving the exact proxy/lighting/trajectory schema for later editors.
    fields = (
        "version", "proxies", "proxyAssetBindings", "lights", "proxyKeyframes",
        "cameraChannels", "trajectory", "durationFrames", "fps", "focalLength",
        "aspectRatio", "actionAxisAngle", "depthMode", "depthRange", "renderResolution",
        "boundShotId",
    )
    snapshot = {key: scene[key] for key in fields if key in scene}
    snapshot["motion_reference_path"] = motion_reference_path
    return snapshot


@router.get("/{project_id}")
async def get_previs_scene(project_id: str):
    """Load the saved previs scene for a project (null when never saved)."""
    path = _scene_path(project_id)
    if not path.exists():
        return {"project_id": project_id, "scene": None}
    try:
        scene = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        raise HTTPException(status_code=500, detail=f"Failed to read previs scene: {e}")
    return {"project_id": project_id, "scene": scene}


@router.put("/{project_id}")
async def save_previs_scene(project_id: str, scene: Dict[str, Any]):
    """Persist the previs scene for a project (overwrites any previous save)."""
    if not isinstance(scene, dict) or "version" not in scene:
        raise HTTPException(status_code=400, detail="Previs scene must be a JSON object with a 'version' field")

    if len(json.dumps(scene).encode("utf-8")) > MAX_SCENE_BYTES:
        raise HTTPException(status_code=413, detail="Previs scene too large (max 5 MB)")

    d = _scene_path(project_id).parent
    d.mkdir(parents=True, exist_ok=True)
    path = _scene_path(project_id)
    path.write_text(json.dumps(scene, indent=2), encoding="utf-8")
    return {"status": "saved", "project_id": project_id, "bytes": path.stat().st_size}


@router.post("/{project_id}/apply")
async def apply_previs_to_shot(project_id: str, request: PrevisApplyRequest):
    """Attach a previs snapshot and optional motion reference to one shot.

    The endpoint stores authoring metadata only. It never opens, decodes, or
    copies the referenced media; the existing generation pipeline consumes the
    path later when the shot is rendered.
    """
    _validate_component(project_id, "project_id")
    _validate_component(request.shot_id, "shot_id")
    if not request.scene or "version" not in request.scene:
        raise HTTPException(status_code=400, detail="Previs scene must include a version field")
    if len(json.dumps(request.scene, ensure_ascii=False, default=str).encode("utf-8")) > MAX_SCENE_BYTES:
        raise HTTPException(status_code=413, detail="Previs scene too large (max 5 MB)")
    motion_reference_path = _validate_motion_reference(request.motion_reference_path, project_id)

    project_dir = VAULT_DIR / project_id
    shots_path = _shots_path(project_id)
    if not project_dir.is_dir() or not shots_path.exists():
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    async with _vault_write_lock():
        shots = _load_project_shots(project_id)
        shot = next((item for item in shots if item.get("id") == request.shot_id), None)
        if shot is None:
            raise HTTPException(status_code=404, detail=f"Shot not found: {request.shot_id}")

        snapshot = _build_previs_snapshot(request.scene, motion_reference_path)
        recipe = shot.get("generation_recipe")
        if not isinstance(recipe, dict):
            recipe = {}
        params = recipe.get("params")
        if not isinstance(params, dict):
            params = {}
        params["previs"] = snapshot
        if motion_reference_path:
            params["previs_reference_video_path"] = motion_reference_path
        else:
            params.pop("previs_reference_video_path", None)
        recipe["params"] = params
        shot["generation_recipe"] = recipe

        trajectory = request.scene.get("trajectory")
        trajectory_preset = trajectory.get("preset") if isinstance(trajectory, dict) else "custom"
        camera_preset = {
            "dolly": "dolly_in",
            "arc": "arc_right",
            "crane": "crane_up",
            "custom": "static",
        }.get(trajectory_preset, "static")
        fps = request.scene.get("fps") or 24
        duration_frames = request.scene.get("durationFrames") or 1
        try:
            duration_seconds = max(0.5, min(30.0, float(duration_frames) / float(fps)))
        except (TypeError, ValueError, ZeroDivisionError):
            duration_seconds = 5.0
        shot["camera_movement"] = {
            "preset": camera_preset,
            "intensity": 1.0,
            "duration_seconds": duration_seconds,
        }
        applied_at = datetime.now(timezone.utc).isoformat()
        shot["previs_reference"] = {
            "scene_version": request.scene.get("version"),
            "motion_reference_path": motion_reference_path,
            "applied_at": applied_at,
        }
        shot["updated_at"] = applied_at
        _save_project_shots(project_id, shots)

    return {
        "status": "applied",
        "project_id": project_id,
        "shot_id": request.shot_id,
        "previs_scene_version": request.scene.get("version"),
        "motion_reference_path": motion_reference_path,
        "camera_movement": shot["camera_movement"],
    }
