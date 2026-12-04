"""Durable checkpoints for the browser-driven scene generation queues."""

import asyncio
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException

router = APIRouter()
STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "scene_queues"
_queue_locks: Dict[str, asyncio.Lock] = {}
_ALLOWED_KINDS = {"frame", "video"}
_ALLOWED_STATUSES = {"running", "paused", "completed", "failed"}
_ALLOWED_FIELDS = {
    "version", "projectId", "sceneId", "modelId", "durationSeconds", "resolution",
    "shotIds", "completedShotIds", "failedShots", "activeShotId",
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
        references = params.get("linked_reference_paths")
        if references is None:
            references = recipe.get("reference_paths") or []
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

    request = ShotVideoGenerateRequest(
        project_id=state["projectId"],
        shot_id=shot["id"],
        prompt=shot.get("description") or shot.get("name", ""),
        model_id=state["modelId"],
        mode="i2v",
        duration_seconds=state.get("durationSeconds", 5),
        resolution=state.get("resolution", "native"),
        first_frame_path=shot.get("frame_image_path"),
        aspect_ratio="16:9",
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


async def shutdown_scene_queue_workers() -> None:
    tasks = list(_queue_workers.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _queue_workers.clear()


@router.post("/{project_id}/{scene_id}/{kind}/start")
async def start_scene_queue(project_id: str, scene_id: str, kind: str, state: Dict[str, Any]):
    _validate_identity(project_id, scene_id)
    path = _queue_path(project_id, scene_id, kind)
    normalized = _normalize_state(project_id, scene_id, state, kind)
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
