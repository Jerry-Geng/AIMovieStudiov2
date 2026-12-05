"""LAN multi-client project presence and metadata/task synchronization state."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from core import project_history
from core.logic.job_ledger import list_jobs


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
STATE_DIR = Path(__file__).resolve().parents[1] / ".state" / "project_sync_sessions"
LEDGER_DIR = Path(__file__).resolve().parents[1] / ".state" / "job_ledger"
SESSION_TTL_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 64
_SESSION_LOCK = threading.RLock()


class SessionCreateRequest(BaseModel):
    client_id: str = Field(min_length=8, max_length=128)
    device_name: str = Field(default="LAN browser", min_length=1, max_length=200)
    platform: str = Field(default="browser", min_length=1, max_length=100)

    @field_validator("client_id", "device_name", "platform")
    @classmethod
    def clean_text(cls, value: str) -> str:
        if "\x00" in value or "/" in value or "\\" in value:
            raise ValueError("session identity cannot contain path separators")
        return value.strip()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_text() -> str:
    return _now().isoformat().replace("+00:00", "Z")


def _safe_id(value: str, label: str) -> None:
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {label}")


def _project_dir(project_id: str) -> Path:
    _safe_id(project_id, "project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _session_path(project_id: str) -> Path:
    _safe_id(project_id, "project id")
    return STATE_DIR / f"{project_id}.json"


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _load_sessions(project_id: str) -> list[dict[str, Any]]:
    path = _session_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    sessions = payload.get("sessions", []) if isinstance(payload, dict) else []
    if not isinstance(sessions, list):
        return []
    cutoff = _now().timestamp() - SESSION_TTL_SECONDS
    return [
        item for item in sessions
        if isinstance(item, dict)
        and isinstance(_parse_time(item.get("last_seen_at")), datetime)
        and _parse_time(item.get("last_seen_at")).timestamp() >= cutoff
    ][-MAX_SESSIONS:]


def _save_sessions(project_id: str, sessions: list[dict[str, Any]]) -> None:
    path = _session_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{project_id}-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump({"version": 1, "sessions": sessions[-MAX_SESSIONS:]}, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _actor(request: Request) -> dict[str, str]:
    actor = getattr(request.state, "auth_user", None)
    if isinstance(actor, dict):
        return {"id": str(actor.get("id") or "local"), "username": str(actor.get("username") or "Local User")}
    return {"id": "local", "username": "Local User"}


def _can_use_session(session: dict[str, Any], request: Request) -> bool:
    return session.get("actor", {}).get("id") == _actor(request)["id"]


def _task_summary(project_id: str) -> tuple[list[dict[str, Any]], str]:
    rows = []
    for record in list_jobs(project_id=project_id, root=LEDGER_DIR):
        status = str(record.get("status") or "unknown")
        state = record.get("state") if isinstance(record.get("state"), dict) else {}
        request = record.get("request_snapshot") if isinstance(record.get("request_snapshot"), dict) else {}
        row = {
            "task_id": f"{record.get('job_type', 'unknown')}:{record.get('job_id', 'unknown')}",
            "job_type": str(record.get("job_type") or "unknown"),
            "status": status,
            "model_id": request.get("model_id") or request.get("modelId") or state.get("modelId"),
            "scene_id": request.get("scene_id") or request.get("sceneId") or state.get("sceneId"),
            "shot_id": request.get("shot_id") or request.get("shotId") or state.get("shotId"),
            "progress": state.get("progress"),
            "updated_at": record.get("updated_at"),
        }
        rows.append(row)
    rows.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return rows[:100], hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _state(project_id: str, project_dir: Path, sessions: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = project_history.metadata_manifest(project_dir)
    tasks, task_hash = _task_summary(project_id)
    overall = hashlib.sha256(f"{manifest['state_hash']}:{task_hash}".encode("utf-8")).hexdigest()
    return {
        "project_id": project_id,
        "project_state_hash": manifest["state_hash"],
        "task_state_hash": task_hash,
        "state_hash": overall,
        "generated_at": _now_text(),
        "metadata_file_count": len(manifest["files"]),
        "active_tasks": [item for item in tasks if str(item["status"]).lower() not in {"completed", "succeeded", "success", "failed", "cancelled", "canceled", "done"}],
        "recent_tasks": tasks,
        "sessions": [
            {
                "session_id": item.get("session_id"),
                "client_id": item.get("client_id"),
                "device_name": item.get("device_name"),
                "platform": item.get("platform"),
                "actor": item.get("actor"),
                "created_at": item.get("created_at"),
                "last_seen_at": item.get("last_seen_at"),
            }
            for item in sessions
        ],
    }


@router.get("/{project_id}/state")
async def get_project_sync_state(project_id: str):
    project_dir = _project_dir(project_id)
    with _SESSION_LOCK:
        sessions = _load_sessions(project_id)
        _save_sessions(project_id, sessions)
    return _state(project_id, project_dir, sessions)


@router.post("/{project_id}/sessions", status_code=201)
async def register_project_sync_session(project_id: str, body: SessionCreateRequest, request: Request):
    project_dir = _project_dir(project_id)
    actor = _actor(request)
    with _SESSION_LOCK:
        sessions = _load_sessions(project_id)
        now = _now_text()
        session = next((item for item in sessions if item.get("client_id") == body.client_id and item.get("actor", {}).get("id") == actor["id"]), None)
        if session is None:
            session = {
                "session_id": f"client_{uuid.uuid4().hex[:16]}",
                "client_id": body.client_id,
                "device_name": body.device_name,
                "platform": body.platform,
                "actor": actor,
                "created_at": now,
            }
            sessions.append(session)
        session.update({"device_name": body.device_name, "platform": body.platform, "last_seen_at": now})
        _save_sessions(project_id, sessions)
    return {"session": session, "state": _state(project_id, project_dir, sessions)}


@router.post("/{project_id}/sessions/{session_id}/heartbeat")
async def heartbeat_project_sync_session(project_id: str, session_id: str, request: Request):
    project_dir = _project_dir(project_id)
    _safe_id(session_id, "session id")
    actor = _actor(request)
    with _SESSION_LOCK:
        sessions = _load_sessions(project_id)
        session = next((item for item in sessions if item.get("session_id") == session_id), None)
        if session is None:
            raise HTTPException(status_code=404, detail="Project sync session not found")
        if not _can_use_session(session, request):
            raise HTTPException(status_code=403, detail="Project sync session belongs to another user")
        session["last_seen_at"] = _now_text()
        session["actor"] = actor
        _save_sessions(project_id, sessions)
    return {"session": session, "state": _state(project_id, project_dir, sessions)}


@router.delete("/{project_id}/sessions/{session_id}")
async def delete_project_sync_session(project_id: str, session_id: str, request: Request):
    _project_dir(project_id)
    _safe_id(session_id, "session id")
    with _SESSION_LOCK:
        sessions = _load_sessions(project_id)
        session = next((item for item in sessions if item.get("session_id") == session_id), None)
        if session is None:
            raise HTTPException(status_code=404, detail="Project sync session not found")
        if not _can_use_session(session, request):
            raise HTTPException(status_code=403, detail="Project sync session belongs to another user")
        _save_sessions(project_id, [item for item in sessions if item.get("session_id") != session_id])
    return {"status": "deleted", "session_id": session_id}
