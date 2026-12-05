"""Durable checkpoints for the browser-driven scene generation queues."""

import asyncio
import hashlib
import json
import os
import uuid
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field
from core.logic.job_ledger import upsert_job

router = APIRouter()
STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "scene_queues"
_queue_locks: Dict[str, asyncio.Lock] = {}
_ALLOWED_KINDS = {"frame", "video"}
_ALLOWED_STATUSES = {"running", "paused", "completed", "failed"}
_ALLOWED_FIELDS = {
    "version", "projectId", "sceneId", "modelId", "durationSeconds", "resolution",
    "shotIds", "completedShotIds", "failedShots", "activeShotId", "batchId",
    "activeJobId", "activeTakeId", "status", "updatedAt", "runner",
}


def _validate_identity(project_id: str, scene_id: Optional[str] = None) -> None:
    for label, value in (("project", project_id), ("scene", scene_id)):
        if value is None:
            continue
        if not value or len(value) > 128 or value in {".", ".."} or "/" in value or "\\" in value:
            raise HTTPException(status_code=400, detail=f"Invalid {label} id")
    assets_dir = (Path(__file__).resolve().parent.parent / "assets").resolve()
    project_dir = (assets_dir / project_id).resolve()
    if project_dir.parent != assets_dir or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")


def _queue_key(project_id: str, scene_id: str, kind: str) -> str:
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    identity = f"{project_id}\0{scene_id}\0{kind}".encode("utf-8")
    return hashlib.sha256(identity).hexdigest()


def _queue_path(project_id: str, scene_id: str, kind: str) -> Path:
    return STATE_DIR / f"{_queue_key(project_id, scene_id, kind)}.json"


def _project_queue_path(project_id: str, kind: str) -> Path:
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    identity = f"{project_id}\0project\0{kind}".encode("utf-8")
    digest = hashlib.sha256(identity).hexdigest()
    return STATE_DIR / f"project-{digest}.json"


def _normalize_project_queue(project_id: str, kind: str, request: dict) -> dict:
    _validate_identity(project_id)
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    if not isinstance(request, dict):
        raise HTTPException(status_code=422, detail="Invalid project queue request")
    model_id = request.get("modelId")
    if not isinstance(model_id, str) or not model_id or len(model_id) > 256:
        raise HTTPException(status_code=422, detail="Invalid queue model id")

    scenes = request.get("scenes")
    if not isinstance(scenes, list) or not scenes or len(scenes) > 500:
        raise HTTPException(status_code=422, detail="Invalid project queue scene list")
    normalized_scenes = []
    seen_scenes = set()
    seen_shots = set()
    total_shots = 0
    for item in scenes:
        if not isinstance(item, dict) or set(item) - {"sceneId", "shotIds"}:
            raise HTTPException(status_code=422, detail="Invalid project queue scene")
        scene_id = item.get("sceneId")
        shot_ids = item.get("shotIds")
        if not isinstance(scene_id, str) or not scene_id or len(scene_id) > 128:
            raise HTTPException(status_code=422, detail="Invalid project queue scene id")
        _validate_identity(project_id, scene_id)
        if scene_id in seen_scenes:
            raise HTTPException(status_code=422, detail="Project queue scenes must be unique")
        seen_scenes.add(scene_id)
        if (
            not isinstance(shot_ids, list)
            or not shot_ids
            or len(shot_ids) > 5000
            or any(not isinstance(shot_id, str) or not shot_id or len(shot_id) > 256 for shot_id in shot_ids)
        ):
            raise HTTPException(status_code=422, detail="Invalid project queue shot list")
        if len(set(shot_ids)) != len(shot_ids) or any(shot_id in seen_shots for shot_id in shot_ids):
            raise HTTPException(status_code=422, detail="Project queue shot ids must be unique")
        seen_shots.update(shot_ids)
        total_shots += len(shot_ids)
        if total_shots > 5000:
            raise HTTPException(status_code=422, detail="Project queue exceeds the shot limit")
        normalized_scenes.append({
            "sceneId": scene_id,
            "shotIds": shot_ids,
            "status": "pending",
            "completedShotIds": [],
            "failedShots": [],
        })
    if total_shots == 0:
        raise HTTPException(status_code=422, detail="Project queue requires at least one shot")

    state = {
        "version": 1,
        "batchId": uuid.uuid4().hex,
        "projectId": project_id,
        "kind": kind,
        "modelId": model_id,
        "scenes": normalized_scenes,
        "completedSceneIds": [],
        "failedSceneIds": [],
        "currentSceneId": None,
        "status": "running",
        "runner": "server",
        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if kind == "video":
        duration = request.get("durationSeconds", 5)
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= 30:
            raise HTTPException(status_code=422, detail="Invalid queue duration")
        resolution = _validate_video_resolution(model_id, request.get("resolution", "native"))
        state["durationSeconds"] = duration
        state["resolution"] = resolution
    return state


async def _load_project_queue(project_id: str, kind: str) -> Optional[dict]:
    return await asyncio.to_thread(_read_state, _project_queue_path(project_id, kind))


async def _save_project_queue(project_id: str, kind: str, state: dict) -> dict:
    state["completedSceneIds"] = [
        item["sceneId"] for item in state.get("scenes", []) if item.get("status") == "completed"
    ]
    state["failedSceneIds"] = [
        item["sceneId"] for item in state.get("scenes", []) if item.get("status") == "failed"
    ]
    state["updatedAt"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    await asyncio.to_thread(_write_state, _project_queue_path(project_id, kind), state)
    return state


def _project_queue_lock(project_id: str) -> asyncio.Lock:
    return _project_queue_locks.setdefault(project_id, asyncio.Lock())


def _start_project_queue_worker(project_id: str, kind: str) -> None:
    key = f"{project_id}:{kind}"
    current = _project_queue_workers.get(key)
    if current and not current.done():
        return
    task = asyncio.create_task(
        _run_project_queue_worker(project_id, kind),
        name=f"project-queue-{kind}-{project_id}",
    )
    _project_queue_workers[key] = task

    def _on_done(completed: asyncio.Task) -> None:
        if _project_queue_workers.get(key) is completed:
            _project_queue_workers.pop(key, None)
        if completed.cancelled():
            return
        error = completed.exception()
        if error:
            print(f"[project-queue] worker failed ({kind}/{project_id}): {type(error).__name__}: {error}")

    task.add_done_callback(_on_done)


class ProjectQueueRetryTarget(BaseModel):
    sceneId: str = Field(min_length=1, max_length=128)
    shotId: str = Field(min_length=1, max_length=256)


def _record_project_child_result(entry: dict, child: dict) -> None:
    """Merge the completed attempt into the scene's full batch history."""
    failures = {
        item["shotId"]: item for item in entry.get("failedShots", [])
        if isinstance(item, dict) and item.get("shotId")
    }
    for shot_id in [*child.get("shotIds", []), *child.get("completedShotIds", [])]:
        failures.pop(shot_id, None)
    for item in child.get("failedShots", []):
        if isinstance(item, dict) and item.get("shotId"):
            failures[item["shotId"]] = item

    entry["completedShotIds"] = [
        shot_id for shot_id in dict.fromkeys([
            *entry.get("completedShotIds", []),
            *child.get("completedShotIds", []),
        ]) if shot_id not in failures
    ]
    entry["failedShots"] = list(failures.values())
    entry["status"] = "failed" if failures or child.get("status") == "failed" else "completed"
    entry.pop("retryShotIds", None)
    entry.pop("errorMessage", None)


async def _run_project_queue_worker(project_id: str, kind: str) -> None:
    lock = _project_queue_lock(project_id)
    try:
        while True:
            should_wait = False
            async with lock:
                state = await _load_project_queue(project_id, kind)
                if not state or state.get("status") != "running":
                    return

                current_scene_id = state.get("currentSceneId")
                if current_scene_id is None:
                    entry = next((item for item in state.get("scenes", []) if item.get("status") == "pending"), None)
                    if entry is None:
                        state["status"] = "failed" if state.get("failedSceneIds") else "completed"
                        await _save_project_queue(project_id, kind, state)
                        return
                    current_scene_id = entry["sceneId"]
                    state["currentSceneId"] = current_scene_id
                    entry["status"] = "running"
                    await _save_project_queue(project_id, kind, state)
                else:
                    entry = next(
                        (item for item in state.get("scenes", []) if item.get("sceneId") == current_scene_id),
                        None,
                    )
                    if entry is None:
                        state["status"] = "failed"
                        state["errorMessage"] = "Active scene is missing from the project queue"
                        await _save_project_queue(project_id, kind, state)
                        return

                child = await _load_checkpoint(_queue_path(project_id, current_scene_id, kind))
                if child and child.get("batchId") == state.get("batchId"):
                    child_status = child.get("status")
                    if child_status == "running":
                        should_wait = True
                    elif child_status == "paused":
                        state["status"] = "paused"
                        await _save_project_queue(project_id, kind, state)
                        return
                    elif child_status in {"completed", "failed"}:
                        _record_project_child_result(entry, child)
                        state["currentSceneId"] = None
                        await _save_project_queue(project_id, kind, state)
                        continue

                if not should_wait:
                    child_state = {
                        "version": 1,
                        "projectId": project_id,
                        "sceneId": current_scene_id,
                        "modelId": state["modelId"],
                        "shotIds": entry.get("retryShotIds") or entry["shotIds"],
                        "completedShotIds": [],
                        "failedShots": [],
                        "status": "running",
                        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "batchId": state["batchId"],
                    }
                    if kind == "video":
                        child_state["durationSeconds"] = state["durationSeconds"]
                        child_state["resolution"] = state["resolution"]
                    try:
                        await start_scene_queue(project_id, current_scene_id, kind, child_state)
                    except HTTPException as exc:
                        entry["status"] = "failed"
                        entry["errorMessage"] = str(exc.detail)
                        state["currentSceneId"] = None
                        await _save_project_queue(project_id, kind, state)
                        continue
                    should_wait = True
            if should_wait:
                await asyncio.sleep(_QUEUE_POLL_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        async with lock:
            state = await _load_project_queue(project_id, kind)
            if state:
                state["status"] = "failed"
                state["errorMessage"] = str(exc)[:4000]
                await _save_project_queue(project_id, kind, state)


def _read_state(path: Path) -> Optional[dict]:
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(envelope, dict) and envelope.get("version") == 1 and isinstance(envelope.get("state"), dict):
        return envelope["state"]
    return None


def _write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.stem}-", suffix=".tmp", delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump({"version": 1, "state": state}, temp_file, ensure_ascii=False, indent=2)
            temp_file.write("\n")
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, path)
        project_id = state.get("projectId")
        batch_id = state.get("batchId") or path.stem
        if isinstance(project_id, str) and isinstance(batch_id, str):
            job_type = "scene_queue" if state.get("sceneId") else "project_queue"
            request_snapshot = {
                key: state.get(key)
                for key in ("projectId", "sceneId", "kind", "modelId", "shotIds", "durationSeconds", "resolution")
                if key in state
            }
            upsert_job(
                job_type,
                batch_id,
                project_id=project_id,
                status=str(state.get("status") or "unknown"),
                request_snapshot=request_snapshot,
                state=state,
                error=state.get("errorMessage"),
            )
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not save scene queue state") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _validate_video_resolution(model_id: str, resolution: Any) -> str:
    if not isinstance(resolution, str) or resolution not in {"native", "fast"}:
        raise HTTPException(status_code=422, detail="Invalid video resolution tier")
    if resolution == "fast":
        from core.drivers import get_video_driver
        driver = get_video_driver(model_id)
        tiers = driver.get_info().resolution_tiers if driver else []
        if "fast" not in tiers:
            raise HTTPException(status_code=422, detail=f"Video model {model_id} does not support fast resolution")
    return resolution


def _normalize_state(project_id: str, scene_id: str, state: dict, kind: Optional[str] = None) -> dict:
    if not isinstance(state, dict) or set(state) - _ALLOWED_FIELDS:
        raise HTTPException(status_code=422, detail="Queue state contains unsupported fields")
    if state.get("version") != 1 or state.get("projectId") != project_id or state.get("sceneId") != scene_id:
        raise HTTPException(status_code=422, detail="Queue state identity does not match the request")
    if state.get("status") not in _ALLOWED_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid queue status")
    model_id = state.get("modelId")
    if not isinstance(model_id, str) or not model_id or len(model_id) > 256:
        raise HTTPException(status_code=422, detail="Invalid queue model id")
    resolution = state.get("resolution", "native")
    if kind == "video":
        resolution = _validate_video_resolution(model_id, resolution)
    elif resolution != "native":
        raise HTTPException(status_code=422, detail="Frame queues only accept the native tier")

    shot_ids = state.get("shotIds")
    completed_ids = state.get("completedShotIds")
    failed_shots = state.get("failedShots")
    if not isinstance(shot_ids, list) or len(shot_ids) > 5000 or any(not isinstance(item, str) or not item or len(item) > 256 for item in shot_ids):
        raise HTTPException(status_code=422, detail="Invalid queue shot list")
    if len(set(shot_ids)) != len(shot_ids):
        raise HTTPException(status_code=422, detail="Queue shot ids must be unique")
    if not isinstance(completed_ids, list) or len(completed_ids) > 5000 or any(not isinstance(item, str) or len(item) > 256 for item in completed_ids):
        raise HTTPException(status_code=422, detail="Invalid completed shot list")
    if not isinstance(failed_shots, list) or len(failed_shots) > 5000:
        raise HTTPException(status_code=422, detail="Invalid failed shot list")
    normalized_failures = []
    for item in failed_shots:
        if not isinstance(item, dict):
            raise HTTPException(status_code=422, detail="Invalid failed shot entry")
        shot_id, name, error = item.get("shotId"), item.get("name"), item.get("error")
        if any(not isinstance(value, str) or len(value) > limit for value, limit in ((shot_id, 256), (name, 512), (error, 4000))):
            raise HTTPException(status_code=422, detail="Invalid failed shot entry")
        normalized_failures.append({"shotId": shot_id, "name": name, "error": error})

    updated_at = state.get("updatedAt")
    if not isinstance(updated_at, str) or len(updated_at) > 64:
        raise HTTPException(status_code=422, detail="Invalid queue timestamp")
    try:
        datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid queue timestamp") from exc

    normalized = {
        "version": 1, "projectId": project_id, "sceneId": scene_id,
        "modelId": model_id, "shotIds": shot_ids,
        "completedShotIds": completed_ids, "failedShots": normalized_failures,
        "status": state["status"], "updatedAt": updated_at,
    }
    batch_id = state.get("batchId")
    if batch_id is not None:
        if not isinstance(batch_id, str) or not batch_id or len(batch_id) > 64:
            raise HTTPException(status_code=422, detail="Invalid project batch id")
        normalized["batchId"] = batch_id

    for field in ("activeShotId", "activeJobId", "activeTakeId"):
        value = state.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > 256):
            raise HTTPException(status_code=422, detail=f"Invalid {field}")
        if value is not None:
            normalized[field] = value
    runner = state.get("runner")
    if runner is not None:
        if runner != "server":
            raise HTTPException(status_code=422, detail="Invalid queue runner")
        normalized["runner"] = runner
    duration = state.get("durationSeconds")
    if kind == "frame" and duration is not None:
        raise HTTPException(status_code=422, detail="Frame queues do not accept a video duration")
    if kind == "video" and duration is None:
        raise HTTPException(status_code=422, detail="Video queues require a duration")
    if duration is not None:
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= 30:
            raise HTTPException(status_code=422, detail="Invalid queue duration")
        normalized["durationSeconds"] = duration
    if kind == "video":
        normalized["resolution"] = resolution
    return normalized


def _timestamp(state: dict) -> datetime:
    value = datetime.fromisoformat(state["updatedAt"].replace("Z", "+00:00"))
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


@router.get("/projects/{project_id}/recoverable")
async def find_recoverable_queue(project_id: str):
    _validate_identity(project_id)
    paths = await asyncio.to_thread(lambda: list(STATE_DIR.glob("*.json")) if STATE_DIR.exists() else [])
    candidate = None
    for path in paths:
        state = await asyncio.to_thread(_read_state, path)
        if not state or state.get("projectId") != project_id or state.get("status") not in {"running", "paused", "failed"}:
            continue
        if not isinstance(state.get("sceneId"), str) or not isinstance(state.get("updatedAt"), str):
            continue
        try:
            timestamp = _timestamp(state)
        except (ValueError, KeyError):
            continue
        if candidate is None or timestamp > candidate[0]:
            candidate = (timestamp, state)
    if candidate is None:
        return {"queue": None}
    state = candidate[1]
    return {"queue": {
        "sceneId": state["sceneId"],
        "kind": "video" if "durationSeconds" in state else "frame",
        "status": state["status"],
        "updatedAt": state["updatedAt"],
    }}


@router.get("/{project_id}/{scene_id}/{kind}")
async def get_scene_queue(project_id: str, scene_id: str, kind: str):
    _validate_identity(project_id, scene_id)
    state = await asyncio.to_thread(_read_state, _queue_path(project_id, scene_id, kind))
    return {"state": state}


@router.put("/{project_id}/{scene_id}/{kind}")
async def save_scene_queue(project_id: str, scene_id: str, kind: str, state: Dict[str, Any]):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    normalized = _normalize_state(project_id, scene_id, state, kind)
    lock = _queue_locks.setdefault(path.name, asyncio.Lock())
    async with lock:
        existing = await asyncio.to_thread(_read_state, path)
        if existing:
            try:
                if _timestamp(existing) > _timestamp(normalized):
                    return {"state": existing, "saved": False}
            except (ValueError, KeyError):
                pass
        await asyncio.to_thread(_write_state, path, normalized)
    return {"state": normalized, "saved": True}


# A single worker lock serializes frame and video queues across projects so
# browser tabs cannot submit competing work to the same local GPU.
_scheduler_lock = asyncio.Lock()
_queue_workers: Dict[str, asyncio.Task] = {}
_project_queue_workers: Dict[str, asyncio.Task] = {}
_project_queue_locks: Dict[str, asyncio.Lock] = {}
_QUEUE_POLL_SECONDS = 3


def _worker_key(project_id: str, scene_id: str, kind: str) -> str:
    return _queue_key(project_id, scene_id, kind)


async def _checkpoint(path: Path, state: dict, preserve_control: bool = True) -> None:
    lock = _queue_locks.setdefault(path.name, asyncio.Lock())
    async with lock:
        if preserve_control:
            existing = await asyncio.to_thread(_read_state, path)
            if existing and existing.get("status") in {"running", "paused"} and state.get("status") in {"running", "paused"}:
                state["status"] = existing["status"]
        state["updatedAt"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        await asyncio.to_thread(_write_state, path, state)


async def _load_checkpoint(path: Path) -> Optional[dict]:
    return await asyncio.to_thread(_read_state, path)


def _start_worker(project_id: str, scene_id: str, kind: str) -> None:
    key = _worker_key(project_id, scene_id, kind)
    current = _queue_workers.get(key)
    if current and not current.done():
        return
    task = asyncio.create_task(_run_queue_worker(project_id, scene_id, kind), name=f"scene-queue-{kind}-{scene_id}")
    _queue_workers[key] = task

    def finished(completed: asyncio.Task) -> None:
        if _queue_workers.get(key) is completed:
            _queue_workers.pop(key, None)
        if completed.cancelled():
            return
        error = completed.exception()
        if error:
            print(f"[scene-queue] worker failed ({kind}/{scene_id}): {type(error).__name__}: {error}")

    task.add_done_callback(finished)


def _status_value(value: Any) -> str:
    if hasattr(value, "value"):
        value = value.value
    return str(value).lower()


def _failed_entry(state: dict, shot_id: str, name: str, message: str) -> None:
    failures = [item for item in state.get("failedShots", []) if item.get("shotId") != shot_id]
    failures.append({"shotId": shot_id, "name": name, "error": message[:4000]})
    state["failedShots"] = failures
    state.pop("activeShotId", None)
    state.pop("activeJobId", None)
    state.pop("activeTakeId", None)


def _completed_entry(state: dict, shot_id: str) -> None:
    state["completedShotIds"] = list(dict.fromkeys([*state.get("completedShotIds", []), shot_id]))
    state["failedShots"] = [item for item in state.get("failedShots", []) if item.get("shotId") != shot_id]
    state.pop("activeShotId", None)
    state.pop("activeJobId", None)
    state.pop("activeTakeId", None)


async def _get_queue_shot(project_id: str, scene_id: str, shot_id: str) -> Optional[dict]:
    from api import routes_shots

    shot = routes_shots._find_shot(project_id, shot_id)
    if not shot or shot.get("scene_id") != scene_id or shot.get("hidden"):
        return None
    return shot


async def _submit_queue_shot(kind: str, state: dict, shot: dict) -> dict:
    from api import routes_shots
    from core.schemas.shot import ShotFrameGenerateRequest, ShotVideoGenerateRequest

    if kind == "frame":
        recipe = shot.get("generation_recipe") or {}
        params = recipe.get("params") or {}
        references = params.get("linked_reference_paths", recipe.get("reference_paths"))
        if not isinstance(references, list):
            references = []
        extra_params = {}
        if params.get("loras"):
            extra_params["loras"] = params["loras"]
        if params.get("checkpoint_override"):
            extra_params["checkpoint_override"] = params["checkpoint_override"]
        if params.get("megapixels") is not None:
            extra_params["megapixels"] = params["megapixels"]
        request = ShotFrameGenerateRequest(
            shot_id=shot["id"],
            prompt=params.get("user_prompt") or shot.get("description") or shot.get("name", ""),
            model_id=state["modelId"],
            negative_prompt=recipe.get("resolved_negative_prompt"),
            width=params.get("width") or 1344,
            height=params.get("height") or 768,
            seed=recipe.get("seed"),
            reference_image_paths=references,
            denoise=recipe.get("denoise"),
            cfg=params.get("cfg"),
            steps=params.get("steps"),
            horizontal_angle=params.get("horizontal_angle"),
            vertical_angle=params.get("vertical_angle"),
            zoom=params.get("zoom"),
            composition_preset=params.get("composition_preset"),
            extra_params=extra_params,
            prompt_override=params.get("prompt_override") or None,
        )
        return await routes_shots.generate_shot_frame(request)

    duration_seconds = shot.get("planned_video_duration_seconds")
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not 1.0 <= duration_seconds <= 30.0
    ):
        duration_seconds = state.get("durationSeconds", 5)
    camera_movement = shot.get("camera_movement")
    if isinstance(camera_movement, dict):
        camera_movement = {
            **camera_movement,
            "duration_seconds": duration_seconds,
        }
    approved_drafts = [
        take for take in shot.get("video_takes", [])
        if take.get("resolution") == "fast" and take.get("approved_for_final")
        and take.get("model_id") == state["modelId"]
    ]
    source_draft = next(
        (take for take in approved_drafts if take.get("selected")),
        approved_drafts[-1] if approved_drafts else None,
    )
    if (
        state.get("resolution", "native") == "native"
        and any(take.get("resolution") == "fast" for take in shot.get("video_takes", []))
        and source_draft is None
    ):
        raise RuntimeError("Select the approved draft's model before rendering at native resolution")
    request = ShotVideoGenerateRequest(
        source_draft_take_id=(
            source_draft["id"] if source_draft and state.get("resolution", "native") == "native" else None
        ),
        project_id=state["projectId"],
        shot_id=shot["id"],
        prompt=shot.get("description") or shot.get("name", ""),
        model_id=state["modelId"],
        mode="i2v",
        duration_seconds=duration_seconds,
        resolution=state.get("resolution", "native"),
        first_frame_path=shot.get("frame_image_path"),
        aspect_ratio="16:9",
        camera_movement=camera_movement,
        skip_continuity=False,
    )
    return await routes_shots.generate_shot_video(request)


async def _poll_queue_job(kind: str, state: dict) -> dict:
    from api import routes_shots

    if kind == "frame":
        return await routes_shots.check_generation_status(state["activeJobId"], state["modelId"])
    return await routes_shots.check_video_status(state["activeJobId"], state["modelId"])


async def _save_completed_frame(state: dict, shot_id: str, response: dict) -> None:
    from api import routes_shots

    frame_path = (response.get("image_urls") or response.get("image_paths") or [None])[0]
    if not frame_path:
        raise RuntimeError("Frame generation completed without returning an image path")
    updated = await routes_shots.update_shot(
        state["projectId"], shot_id,
        {"frame_image_path": frame_path, "status": "frame_generated"},
    )
    if updated.get("id") != shot_id or updated.get("frame_image_path") != frame_path:
        raise RuntimeError("Generated frame could not be saved to the shot")


async def _verify_completed_video(state: dict, shot_id: str) -> None:
    from api import routes_shots

    shot = routes_shots._find_shot(state["projectId"], shot_id)
    take_id = state.get("activeTakeId")
    if not shot or not take_id or not any(take.get("id") == take_id for take in shot.get("video_takes", [])):
        raise RuntimeError("Video completed but its take was not saved to the shot")


def _video_queue_candidate_action(state: dict, shot: dict) -> str:
    takes = shot.get("video_takes") or []
    fast_takes = [take for take in takes if take.get("resolution") == "fast"]
    native_takes = [take for take in takes if take.get("resolution", "native") != "fast"]
    if state.get("resolution", "native") == "fast":
        return "completed" if shot.get("video_clip_path") or takes else "submit"
    if native_takes:
        return "completed"
    if fast_takes:
        if any(take.get("approved_for_final") for take in fast_takes):
            return "submit"
        raise RuntimeError("Approve a fast draft before rendering this shot at native resolution")
    return "completed" if shot.get("video_clip_path") else "submit"


async def _run_queue_worker(project_id: str, scene_id: str, kind: str) -> None:
    path = _queue_path(project_id, scene_id, kind)
    async with _scheduler_lock:
        consecutive_errors = 0
        while True:
            state = await _load_checkpoint(path)
            if not state:
                return
            if state.get("status") not in {"running", "paused"}:
                return

            active_shot_id = state.get("activeShotId")
            active_job_id = state.get("activeJobId")
            if active_shot_id and not active_job_id:
                # The provider may have accepted a request just before a crash.
                # Do not silently submit a duplicate without its provider job ID.
                _failed_entry(
                    state, active_shot_id, active_shot_id,
                    "Worker restarted while submitting this shot; check the provider before retrying to avoid duplicate generation.",
                )
                await _checkpoint(path, state)
                continue

            if active_shot_id and active_job_id:
                try:
                    response = await _poll_queue_job(kind, state)
                    consecutive_errors = 0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    consecutive_errors += 1
                    if consecutive_errors >= 5:
                        _failed_entry(state, active_shot_id, active_shot_id, f"Status polling failed repeatedly: {exc}")
                        await _checkpoint(path, state)
                        consecutive_errors = 0
                    else:
                        await asyncio.sleep(_QUEUE_POLL_SECONDS)
                    continue

                status = _status_value(response.get("status", ""))
                if status in {"pending", "in_queue", "processing", "running"}:
                    await asyncio.sleep(_QUEUE_POLL_SECONDS)
                    continue
                if status == "failed":
                    _failed_entry(state, active_shot_id, active_shot_id, response.get("error_message") or "Generation failed")
                    await _checkpoint(path, state)
                    continue
                if status != "completed":
                    _failed_entry(state, active_shot_id, active_shot_id, f"Unknown provider status: {status or 'empty'}")
                    await _checkpoint(path, state)
                    continue

                try:
                    if kind == "frame":
                        await _save_completed_frame(state, active_shot_id, response)
                    else:
                        await _verify_completed_video(state, active_shot_id)
                    _completed_entry(state, active_shot_id)
                except Exception as exc:
                    _failed_entry(state, active_shot_id, active_shot_id, str(exc))
                await _checkpoint(path, state)
                if state.get("status") == "paused":
                    return
                continue

            if state.get("status") == "paused":
                return

            completed = set(state.get("completedShotIds", []))
            failed = {item.get("shotId") for item in state.get("failedShots", [])}
            shot_id = next((item for item in state.get("shotIds", []) if item not in completed and item not in failed), None)
            if shot_id is None:
                state["status"] = "failed" if state.get("failedShots") else "completed"
                await _checkpoint(path, state)
                return

            state["activeShotId"] = shot_id
            state.pop("activeJobId", None)
            state.pop("activeTakeId", None)
            await _checkpoint(path, state)
            if state.get("status") == "paused":
                state.pop("activeShotId", None)
                await _checkpoint(path, state)
                return
            shot = None
            try:
                shot = await _get_queue_shot(project_id, scene_id, shot_id)
                if not shot:
                    raise RuntimeError("Shot no longer belongs to this scene")
                if kind == "frame":
                    if shot.get("frame_image_path"):
                        _completed_entry(state, shot_id)
                        await _checkpoint(path, state)
                        continue
                else:
                    if not shot.get("frame_image_path"):
                        raise RuntimeError("Shot has no storyboard frame")
                    if _video_queue_candidate_action(state, shot) == "completed":
                        _completed_entry(state, shot_id)
                        await _checkpoint(path, state)
                        continue

                response = await _submit_queue_shot(kind, state, shot)
                status = _status_value(response.get("status", ""))
                if status == "failed":
                    raise RuntimeError(response.get("error_message") or "Could not submit generation")
                if status == "completed":
                    if kind == "frame":
                        await _save_completed_frame(state, shot_id, response)
                    else:
                        # Poll once through the normal status route so video take
                        # persistence remains identical to single-shot generation.
                        state["activeJobId"] = response.get("job_id")
                        state["activeTakeId"] = response.get("take_id")
                        await _checkpoint(path, state)
                        continue
                    _completed_entry(state, shot_id)
                    await _checkpoint(path, state)
                    continue

                job_id = response.get("job_id")
                if not job_id:
                    raise RuntimeError("Generation service did not return a job id")
                state["activeJobId"] = job_id
                if kind == "video":
                    take_id = response.get("take_id")
                    if not take_id:
                        raise RuntimeError("Video service did not return a take id")
                    state["activeTakeId"] = take_id
                await _checkpoint(path, state)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _failed_entry(state, shot_id, shot.get("name", shot_id) if shot else shot_id, str(exc))
                await _checkpoint(path, state)


async def resume_saved_scene_queues() -> None:
    paths = await asyncio.to_thread(lambda: list(STATE_DIR.glob("*.json")) if STATE_DIR.exists() else [])
    for path in paths:
        state = await _load_checkpoint(path)
        if not state or state.get("runner") != "server" or state.get("status") not in {"running", "paused"}:
            continue
        if state.get("status") == "paused" and not state.get("activeJobId"):
            continue
        project_id, scene_id = state.get("projectId"), state.get("sceneId")
        kind = "video" if "durationSeconds" in state else "frame"
        if isinstance(project_id, str) and isinstance(scene_id, str) and kind in _ALLOWED_KINDS:
            try:
                _validate_identity(project_id, scene_id)
            except HTTPException:
                continue
            _start_worker(project_id, scene_id, kind)

    project_paths = await asyncio.to_thread(
        lambda: list(STATE_DIR.glob("project-*.json")) if STATE_DIR.exists() else []
    )
    for path in project_paths:
        state = await asyncio.to_thread(_read_state, path)
        if not state or state.get("runner") != "server" or state.get("status") != "running":
            continue
        project_id, kind = state.get("projectId"), state.get("kind")
        if isinstance(project_id, str) and kind in _ALLOWED_KINDS:
            try:
                _validate_identity(project_id)
            except HTTPException:
                continue
            _start_project_queue_worker(project_id, kind)


async def shutdown_scene_queue_workers() -> None:
    tasks = list(_queue_workers.values()) + list(_project_queue_workers.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _queue_workers.clear()
    _project_queue_workers.clear()


@router.post("/{project_id}/{scene_id}/{kind}/start")
async def start_scene_queue(project_id: str, scene_id: str, kind: str, state: Dict[str, Any]):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    normalized = _normalize_state(project_id, scene_id, state, kind)
    project_queue = await _load_project_queue(project_id, kind)
    if (
        project_queue
        and project_queue.get("status") in {"running", "paused"}
        and any(item.get("sceneId") == scene_id for item in project_queue.get("scenes", []))
        and (
            normalized.get("batchId") != project_queue.get("batchId")
            or project_queue.get("currentSceneId") != scene_id
        )
    ):
        raise HTTPException(status_code=409, detail="This scene is controlled by the active project queue")
    if normalized["status"] != "running" or not normalized["shotIds"]:
        raise HTTPException(status_code=422, detail="A running queue with at least one shot is required")
    lock = _queue_locks.setdefault(path.name, asyncio.Lock())
    async with lock:
        existing = await asyncio.to_thread(_read_state, path)
        if existing and existing.get("status") in {"running", "paused"}:
            raise HTTPException(status_code=409, detail="A queue is already active for this scene")
        normalized["runner"] = "server"
        normalized["updatedAt"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        await asyncio.to_thread(_write_state, path, normalized)
    _start_worker(project_id, scene_id, kind)
    return {"state": normalized}


@router.post("/{project_id}/{scene_id}/{kind}/pause")
async def pause_scene_queue(project_id: str, scene_id: str, kind: str):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    state = await _load_checkpoint(path)
    if not state:
        raise HTTPException(status_code=404, detail="Scene queue not found")
    if state.get("status") != "running":
        raise HTTPException(status_code=409, detail="Scene queue is not running")
    state["status"] = "paused"
    await _checkpoint(path, state, preserve_control=False)
    return {"state": state}


@router.post("/{project_id}/{scene_id}/{kind}/resume")
async def resume_scene_queue(project_id: str, scene_id: str, kind: str):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    state = await _load_checkpoint(path)
    if not state:
        raise HTTPException(status_code=404, detail="Scene queue not found")
    if state.get("status") != "paused":
        raise HTTPException(status_code=409, detail="Only a paused queue can be resumed")
    state["status"] = "running"
    state["runner"] = "server"
    await _checkpoint(path, state, preserve_control=False)
    _start_worker(project_id, scene_id, kind)
    return {"state": state}


@router.post("/{project_id}/{scene_id}/{kind}/retry")
async def retry_scene_queue(project_id: str, scene_id: str, kind: str, settings: Optional[Dict[str, Any]] = Body(default=None)):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    state = await _load_checkpoint(path)
    if not state:
        raise HTTPException(status_code=404, detail="Scene queue not found")
    failed_entries = [
        item for item in state.get("failedShots", [])
        if isinstance(item, dict) and isinstance(item.get("shotId"), str) and item.get("shotId")
    ]
    failed_ids = [item["shotId"] for item in failed_entries]
    if not failed_ids or state.get("status") in {"running", "paused"}:
        raise HTTPException(status_code=409, detail="There are no retryable failed shots")

    requested_ids = settings.get("shotIds") if settings is not None else None
    if requested_ids is None:
        remaining_failures = []
    else:
        if (
            not isinstance(requested_ids, list)
            or not requested_ids
            or len(requested_ids) > 5000
            or any(not isinstance(shot_id, str) or not shot_id or len(shot_id) > 256 for shot_id in requested_ids)
        ):
            raise HTTPException(status_code=422, detail="Invalid retry shot list")
        if len(set(requested_ids)) != len(requested_ids):
            raise HTTPException(status_code=422, detail="Retry shot ids must be unique")
        requested_set = set(requested_ids)
        if not requested_set.issubset(set(failed_ids)):
            raise HTTPException(status_code=409, detail="Requested shot is not in the failed shot list")
        remaining_failures = [
            item for item in failed_entries if item["shotId"] not in requested_set
        ]

    if settings:
        model_id = settings.get("modelId")
        duration = settings.get("durationSeconds")
        resolution = settings.get("resolution")
        if model_id is not None:
            if not isinstance(model_id, str) or not model_id or len(model_id) > 256:
                raise HTTPException(status_code=422, detail="Invalid queue model id")
            state["modelId"] = model_id
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= 300:
                raise HTTPException(status_code=422, detail="Invalid queue duration")
            state["durationSeconds"] = duration
        if resolution is not None:
            if kind != "video":
                raise HTTPException(status_code=422, detail="Frame queues do not accept a video resolution tier")
            state["resolution"] = resolution
    if kind == "video":
        state["resolution"] = _validate_video_resolution(state["modelId"], state.get("resolution", "native"))
    else:
        state.pop("resolution", None)
    state["shotIds"] = failed_ids
    state["completedShotIds"] = []
    state["failedShots"] = remaining_failures
    state.pop("activeShotId", None)
    state.pop("activeJobId", None)
    state.pop("activeTakeId", None)
    state["status"] = "running"
    state["runner"] = "server"
    await _checkpoint(path, state, preserve_control=False)
    _start_worker(project_id, scene_id, kind)
    return {"state": state}

@router.get("/projects/{project_id}/batch/{kind}")
async def get_project_queue(project_id: str, kind: str):
    _validate_identity(project_id)
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    async with _project_queue_lock(project_id):
        state = await _load_project_queue(project_id, kind)
        if not state:
            return {"state": None, "currentQueue": None}

        changed = False
        if state.get("status") in {"failed", "completed"}:
            for item in state.get("scenes", []):
                if item.get("status") != "failed":
                    continue
                child = await _load_checkpoint(_queue_path(project_id, item["sceneId"], kind))
                if (
                    not child
                    or child.get("batchId") != state.get("batchId")
                    or child.get("status") not in {"completed", "failed"}
                ):
                    continue
                before = dict(item)
                _record_project_child_result(item, child)
                changed = changed or item != before

            if changed:
                if not any(item.get("status") in {"pending", "running"} for item in state.get("scenes", [])):
                    state["currentSceneId"] = None
                    state["status"] = (
                        "failed"
                        if any(item.get("status") == "failed" for item in state.get("scenes", []))
                        else "completed"
                    )
                await _save_project_queue(project_id, kind, state)

        current_queue = None
        current_scene_id = state.get("currentSceneId")
        if current_scene_id:
            child = await _load_checkpoint(_queue_path(project_id, current_scene_id, kind))
            if child and child.get("batchId") == state.get("batchId"):
                current_queue = {
                    "status": child.get("status"),
                    "shotIds": child.get("shotIds", []),
                    "completedShotIds": child.get("completedShotIds", []),
                    "failedShots": child.get("failedShots", []),
                    "activeShotId": child.get("activeShotId"),
                }
        return {"state": state, "currentQueue": current_queue}


@router.post("/projects/{project_id}/batch/{kind}/start")
async def start_project_queue(project_id: str, kind: str, request: Dict[str, Any] = Body(...)):
    state = _normalize_project_queue(project_id, kind, request)
    lock = _project_queue_lock(project_id)
    async with lock:
        for other_kind in _ALLOWED_KINDS:
            existing_batch = await _load_project_queue(project_id, other_kind)
            if existing_batch and existing_batch.get("status") in {"running", "paused"}:
                raise HTTPException(status_code=409, detail="A project generation queue is already active")
        for item in state["scenes"]:
            child = await _load_checkpoint(_queue_path(project_id, item["sceneId"], kind))
            if child and child.get("status") in {"running", "paused"}:
                raise HTTPException(
                    status_code=409,
                    detail=f"A scene queue is already active for scene {item['sceneId']}",
                )
        await _save_project_queue(project_id, kind, state)
    _start_project_queue_worker(project_id, kind)
    return await get_project_queue(project_id, kind)


@router.post("/projects/{project_id}/batch/{kind}/pause")
async def pause_project_queue(project_id: str, kind: str):
    _validate_identity(project_id)
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    lock = _project_queue_lock(project_id)
    async with lock:
        state = await _load_project_queue(project_id, kind)
        if not state or state.get("status") != "running":
            raise HTTPException(status_code=409, detail="Project queue is not running")
        state["status"] = "paused"
        current_scene_id = state.get("currentSceneId")
        await _save_project_queue(project_id, kind, state)
    if current_scene_id:
        try:
            await pause_scene_queue(project_id, current_scene_id, kind)
        except HTTPException as exc:
            if exc.status_code not in {404, 409}:
                raise
    return await get_project_queue(project_id, kind)


@router.post("/projects/{project_id}/batch/{kind}/resume")
async def resume_project_queue(project_id: str, kind: str):
    _validate_identity(project_id)
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    lock = _project_queue_lock(project_id)
    async with lock:
        state = await _load_project_queue(project_id, kind)
        if not state or state.get("status") != "paused":
            raise HTTPException(status_code=409, detail="Project queue is not paused")
        current_scene_id = state.get("currentSceneId")
        if current_scene_id:
            child = await _load_checkpoint(_queue_path(project_id, current_scene_id, kind))
            if child and child.get("batchId") == state.get("batchId") and child.get("status") == "paused":
                await resume_scene_queue(project_id, current_scene_id, kind)
        state["status"] = "running"
        await _save_project_queue(project_id, kind, state)
    _start_project_queue_worker(project_id, kind)
    return await get_project_queue(project_id, kind)


@router.post("/projects/{project_id}/batch/{kind}/retry")
async def retry_project_queue(
    project_id: str, kind: str, target: Optional[ProjectQueueRetryTarget] = Body(default=None),
):
    _validate_identity(project_id, target.sceneId if target else None)
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=404, detail="Unknown queue kind")
    lock = _project_queue_lock(project_id)
    async with lock:
        state = await _load_project_queue(project_id, kind)
        if not state or state.get("status") not in {"failed", "completed"}:
            raise HTTPException(status_code=409, detail="Project queue has no retryable failures")
        for other_kind in _ALLOWED_KINDS - {kind}:
            other = await _load_project_queue(project_id, other_kind)
            if other and other.get("status") in {"running", "paused"}:
                raise HTTPException(status_code=409, detail="Another project generation queue is active")

        retry_count = 0
        for item in state.get("scenes", []):
            scene_id = item["sceneId"]
            if item.get("status") != "failed" or (target and scene_id != target.sceneId):
                continue

            child = await _load_checkpoint(_queue_path(project_id, scene_id, kind))
            if child and child.get("status") in {"running", "paused"}:
                raise HTTPException(status_code=409, detail=f"Scene queue is still active for scene {scene_id}")
            if child and child.get("batchId") == state.get("batchId") and child.get("status") in {"completed", "failed"}:
                _record_project_child_result(item, child)
            if item.get("status") != "failed":
                continue

            failures = {
                failed["shotId"] for failed in item.get("failedShots", [])
                if isinstance(failed, dict) and failed.get("shotId")
            }
            if target:
                if target.shotId not in failures or target.shotId not in item.get("shotIds", []):
                    raise HTTPException(status_code=409, detail="This shot has no retryable failure in the project queue")
                retry_ids = [target.shotId]
            else:
                # Scene startup failures may have no per-shot errors yet.
                completed = set(item.get("completedShotIds", []))
                retry_ids = [
                    shot_id for shot_id in item.get("shotIds", [])
                    if shot_id not in completed and (not failures or shot_id in failures)
                ]

            if not retry_ids:
                item["status"] = "completed"
                item["failedShots"] = []
                item.pop("retryShotIds", None)
                item.pop("errorMessage", None)
                continue

            item["retryShotIds"] = retry_ids
            item["status"] = "pending"
            # Keep old failures on disk until an attempt actually completes.
            # The UI hides the old errors for the shots currently being retried.
            item.pop("errorMessage", None)
            retry_count += 1

        if not retry_count:
            if target:
                raise HTTPException(status_code=409, detail="This shot has no retryable failure in the project queue")
            state["currentSceneId"] = None
            state["status"] = (
                "failed"
                if any(item.get("status") == "failed" for item in state.get("scenes", []))
                else "completed"
            )
            await _save_project_queue(project_id, kind, state)
            return {"state": state, "currentQueue": None}

        state["batchId"] = uuid.uuid4().hex
        state["currentSceneId"] = None
        state["status"] = "running"
        state.pop("errorMessage", None)
        await _save_project_queue(project_id, kind, state)
    _start_project_queue_worker(project_id, kind)
    return await get_project_queue(project_id, kind)
