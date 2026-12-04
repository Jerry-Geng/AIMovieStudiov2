"""Durable checkpoints for the browser-driven scene generation queues."""

import asyncio
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException

router = APIRouter()
STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "scene_queues"
_queue_locks: Dict[str, asyncio.Lock] = {}
_ALLOWED_KINDS = {"frame", "video"}
_ALLOWED_STATUSES = {"running", "paused", "completed", "failed"}
_ALLOWED_FIELDS = {
    "version", "projectId", "sceneId", "modelId", "durationSeconds",
    "shotIds", "completedShotIds", "failedShots", "activeShotId",
    "activeJobId", "activeTakeId", "status", "updatedAt",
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


def _normalize_state(project_id: str, scene_id: str, state: dict) -> dict:
    if not isinstance(state, dict) or set(state) - _ALLOWED_FIELDS:
        raise HTTPException(status_code=422, detail="Queue state contains unsupported fields")
    if state.get("version") != 1 or state.get("projectId") != project_id or state.get("sceneId") != scene_id:
        raise HTTPException(status_code=422, detail="Queue state identity does not match the request")
    if state.get("status") not in _ALLOWED_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid queue status")
    model_id = state.get("modelId")
    if not isinstance(model_id, str) or not model_id or len(model_id) > 256:
        raise HTTPException(status_code=422, detail="Invalid queue model id")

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
    duration = state.get("durationSeconds")
    if duration is not None:
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= 300:
            raise HTTPException(status_code=422, detail="Invalid queue duration")
        normalized["durationSeconds"] = duration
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
    normalized = _normalize_state(project_id, scene_id, state)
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
