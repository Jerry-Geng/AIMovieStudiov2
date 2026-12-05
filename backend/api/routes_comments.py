"""Project-scoped review comments with version-aware targets.

Comments store structured references and target snapshots only.  Loading or
listing comments never opens image, video, or audio media files.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock
from core import auth


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

CommentTargetType = Literal["scene", "shot", "asset", "take", "timeline_clip"]
CommentStatus = Literal["open", "in_progress", "resolved", "reopened", "wont_fix"]


class CommentReferenceInput(BaseModel):
    target_type: CommentTargetType
    target_id: str = Field(min_length=1, max_length=256)
    version: Optional[str] = Field(default=None, max_length=256)
    label: str = Field(default="", max_length=300)


class CommentCreateRequest(BaseModel):
    target_type: CommentTargetType
    target_id: str = Field(min_length=1, max_length=256)
    target_version: Optional[str] = Field(default=None, max_length=256)
    body: str = Field(min_length=1, max_length=10000)
    parent_id: Optional[str] = Field(default=None, max_length=128)
    assignee_id: Optional[str] = Field(default=None, max_length=128)
    references: list[CommentReferenceInput] = Field(default_factory=list, max_length=20)

    @field_validator("body")
    @classmethod
    def clean_body(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("comment body cannot contain a NUL byte")
        value = value.strip()
        if not value:
            raise ValueError("comment body cannot be empty")
        return value


class CommentUpdateRequest(BaseModel):
    body: Optional[str] = Field(default=None, min_length=1, max_length=10000)
    status: Optional[CommentStatus] = None
    assignee_id: Optional[str] = Field(default=None, max_length=128)
    references: Optional[list[CommentReferenceInput]] = Field(default=None, max_length=20)
    expected_revision: Optional[int] = Field(default=None, ge=1)

    @field_validator("body")
    @classmethod
    def clean_body(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("comment body cannot contain a NUL byte")
        return value.strip() if value is not None else None


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _comments_path(project_id: str) -> Path:
    return _project_dir(project_id) / "comments.json"


def _load_json_list(path: Path, label: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read {label}: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get(label), list):
        payload = payload[label]
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail=f"{label} must contain a list")
    return [item for item in payload if isinstance(item, dict)]


def _load_comments(project_id: str) -> list[dict]:
    path = _comments_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read comments: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("comments"), list):
        payload = payload["comments"]
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="comments must contain a list")
    return [item for item in payload if isinstance(item, dict)]


def _save_comments(project_id: str, comments: list[dict]) -> None:
    path = _comments_path(project_id)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps({"version": 1, "comments": comments}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def _stable_version(kind: str, entity: dict[str, Any]) -> str:
    for key in ("revision", "source_version", "version", "updated_at", "created_at"):
        value = entity.get(key)
        if value is not None:
            return str(value)
    payload = json.dumps(entity, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(f"{kind}:{payload}".encode("utf-8")).hexdigest()[:16]


def _target_from_entity(target_type: str, target_id: str, entity: dict[str, Any], **extra: Any) -> dict[str, Any]:
    snapshot = {
        "target_type": target_type,
        "target_id": target_id,
        "label": entity.get("name") or entity.get("title") or target_id,
        "version": _stable_version(target_type, entity),
    }
    for key, value in extra.items():
        if value is not None:
            snapshot[key] = value
    return snapshot


def _resolve_target(project_id: str, target_type: CommentTargetType, target_id: str) -> dict[str, Any]:
    project_dir = _project_dir(project_id)
    if target_type == "scene":
        entities = _load_json_list(project_dir / "scenes.json", "scenes")
        entity = next((item for item in entities if item.get("id") == target_id), None)
        if entity:
            return _target_from_entity(target_type, target_id, entity)
    elif target_type == "shot":
        entities = _load_json_list(project_dir / "shots.json", "shots")
        entity = next((item for item in entities if item.get("id") == target_id), None)
        if entity:
            return _target_from_entity(target_type, target_id, entity, scene_id=entity.get("scene_id"))
    elif target_type == "asset":
        entities = _load_json_list(project_dir / "assets.json", "assets")
        entity = next((item for item in entities if item.get("id") == target_id), None)
        if entity:
            return _target_from_entity(target_type, target_id, entity, asset_type=entity.get("type"))
    elif target_type == "take":
        shots = _load_json_list(project_dir / "shots.json", "shots")
        for shot in shots:
            for take in shot.get("video_takes", []) if isinstance(shot.get("video_takes"), list) else []:
                if isinstance(take, dict) and take.get("id") == target_id:
                    return _target_from_entity(target_type, target_id, take, shot_id=shot.get("id"))
    elif target_type == "timeline_clip":
        timeline_path = project_dir / "timeline.json"
        if timeline_path.exists():
            try:
                timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=500, detail=f"Could not read timeline: {exc}") from exc
            for track_key in ("videoTracks", "audioTracks", "subtitleTracks"):
                for track in timeline.get(track_key, []) if isinstance(timeline, dict) else []:
                    for clip in track.get("clips", []) if isinstance(track, dict) else []:
                        if isinstance(clip, dict) and str(clip.get("id")) == target_id:
                            return _target_from_entity(
                                target_type, target_id, clip,
                                track_id=track.get("id"), track_kind=track_key,
                            )
    raise HTTPException(status_code=404, detail=f"{target_type} target not found")


def _target_state(project_id: str, target: dict[str, Any]) -> dict[str, Any]:
    try:
        current = _resolve_target(project_id, target["target_type"], target["target_id"])
    except HTTPException as exc:
        if exc.status_code == 404:
            return {"state": "missing", "current_version": None, "current_snapshot": None}
        raise
    expected = str(target.get("version") or "")
    current_version = str(current.get("version") or "")
    return {
        "state": "current" if expected == current_version else "stale",
        "current_version": current_version,
        "current_snapshot": current,
    }


def _author(request: Request) -> dict[str, str]:
    user = getattr(request.state, "auth_user", None)
    if user:
        return {"id": str(user.get("id")), "username": str(user.get("username", ""))}
    return {"id": "local", "username": "Local User"}


def _validate_assignee(assignee_id: Optional[str]) -> Optional[str]:
    if not assignee_id:
        return None
    value = assignee_id.strip()
    if not value:
        return None
    if auth.auth_enabled() and not auth.user_by_id(value):
        raise HTTPException(status_code=404, detail="Assignee not found")
    return value


def _reference_snapshot(project_id: str, reference: CommentReferenceInput) -> dict[str, Any]:
    current = _resolve_target(project_id, reference.target_type, reference.target_id)
    return {
        "target_type": reference.target_type,
        "target_id": reference.target_id,
        "version": reference.version or current["version"],
        "label": reference.label or current.get("label") or reference.target_id,
        "snapshot": current,
    }


def _find_comment(comments: list[dict], comment_id: str) -> dict:
    comment = next((item for item in comments if item.get("id") == comment_id), None)
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")
    return comment


def _public_comment(project_id: str, comment: dict) -> dict[str, Any]:
    result = dict(comment)
    target = dict(result.get("target") or {})
    result["target_state"] = _target_state(project_id, target)
    result["reply_count"] = 0
    return result


def _public_comments(project_id: str, comments: list[dict]) -> list[dict]:
    by_parent: dict[str, int] = {}
    for comment in comments:
        parent_id = comment.get("parent_id")
        if parent_id:
            by_parent[parent_id] = by_parent.get(parent_id, 0) + 1
    result = []
    for comment in comments:
        public = _public_comment(project_id, comment)
        public["reply_count"] = by_parent.get(comment.get("id"), 0)
        result.append(public)
    return result


def _ensure_parent(comments: list[dict], request: CommentCreateRequest, target: dict[str, Any]) -> Optional[str]:
    if not request.parent_id:
        return None
    parent = _find_comment(comments, request.parent_id)
    parent_target = parent.get("target") or {}
    if parent_target.get("target_type") != target["target_type"] or parent_target.get("target_id") != target["target_id"]:
        raise HTTPException(status_code=409, detail="Reply target does not match parent comment")
    return str(parent.get("thread_id") or parent.get("id"))


def _update_status(comment: dict, status: CommentStatus, actor: dict[str, str]) -> None:
    now = datetime.utcnow().isoformat()
    comment["status"] = status
    comment["revision"] = int(comment.get("revision", 1)) + 1
    comment["updated_at"] = now
    if status == "resolved":
        comment["resolved_at"] = now
        comment["resolved_by"] = actor
    elif comment.get("resolved_at"):
        comment["resolved_at"] = None
        comment["resolved_by"] = None


@router.get("/{project_id}")
async def list_comments(
    project_id: str,
    target_type: Optional[CommentTargetType] = None,
    target_id: Optional[str] = Query(default=None, max_length=256),
    status: Optional[CommentStatus] = None,
    assigned_to: Optional[str] = Query(default=None, max_length=128),
    include_resolved: bool = True,
):
    _project_dir(project_id)
    comments = _load_comments(project_id)
    if target_type:
        comments = [item for item in comments if (item.get("target") or {}).get("target_type") == target_type]
    if target_id:
        comments = [item for item in comments if (item.get("target") or {}).get("target_id") == target_id]
    if status:
        comments = [item for item in comments if item.get("status") == status]
    if assigned_to:
        comments = [item for item in comments if item.get("assignee_id") == assigned_to]
    if not include_resolved:
        comments = [item for item in comments if item.get("status") not in {"resolved", "wont_fix"}]
    return {"project_id": project_id, "comments": _public_comments(project_id, comments)}


@router.get("/{project_id}/summary")
async def comment_summary(project_id: str):
    _project_dir(project_id)
    comments = _load_comments(project_id)
    counts = {value: 0 for value in ("open", "in_progress", "resolved", "reopened", "wont_fix")}
    for comment in comments:
        status = comment.get("status", "open")
        counts[status] = counts.get(status, 0) + 1
    return {"project_id": project_id, "total": len(comments), "by_status": counts}


@router.post("/{project_id}", status_code=201)
async def create_comment(project_id: str, request: Request, body: CommentCreateRequest):
    _project_dir(project_id)
    target = _resolve_target(project_id, body.target_type, body.target_id)
    assignee_id = _validate_assignee(body.assignee_id)
    references = [_reference_snapshot(project_id, item) for item in body.references]
    async with _vault_write_lock():
        comments = _load_comments(project_id)
        thread_id = _ensure_parent(comments, body, target)
        now = datetime.utcnow().isoformat()
        comment_id = f"comment_{uuid.uuid4().hex[:12]}"
        if thread_id is None:
            thread_id = comment_id
        comment = {
            "id": comment_id,
            "project_id": project_id,
            "thread_id": thread_id,
            "parent_id": body.parent_id,
            "target": {
                "target_type": body.target_type,
                "target_id": body.target_id,
                "version": body.target_version or target["version"],
                "snapshot": target,
            },
            "body": body.body,
            "author": _author(request),
            "assignee_id": assignee_id,
            "references": references,
            "status": "open",
            "revision": 1,
            "created_at": now,
            "updated_at": now,
            "resolved_at": None,
            "resolved_by": None,
        }
        comments.append(comment)
        _save_comments(project_id, comments)
    return _public_comment(project_id, comment)


@router.get("/{project_id}/{comment_id}")
async def get_comment(project_id: str, comment_id: str):
    _project_dir(project_id)
    return _public_comment(project_id, _find_comment(_load_comments(project_id), comment_id))


@router.put("/{project_id}/{comment_id}")
async def update_comment(project_id: str, comment_id: str, request: Request, body: CommentUpdateRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        comments = _load_comments(project_id)
        comment = _find_comment(comments, comment_id)
        expected = body.expected_revision
        if expected is not None and expected != int(comment.get("revision", 1)):
            raise HTTPException(status_code=409, detail="Comment changed in another session")
        changes = body.model_dump(exclude_unset=True)
        changes.pop("expected_revision", None)
        if "body" in changes and changes["body"] is None:
            changes.pop("body")
        if "assignee_id" in changes:
            changes["assignee_id"] = _validate_assignee(changes["assignee_id"])
        if "references" in changes and changes["references"] is not None:
            changes["references"] = [_reference_snapshot(project_id, item) for item in body.references or []]
        now = datetime.utcnow().isoformat()
        for key, value in changes.items():
            if key == "status":
                continue
            comment[key] = value
        if "status" in changes:
            _update_status(comment, changes["status"], _author(request))
        else:
            comment["revision"] = int(comment.get("revision", 1)) + 1
            comment["updated_at"] = now
        _save_comments(project_id, comments)
    return _public_comment(project_id, comment)


async def _set_comment_status(project_id: str, comment_id: str, request: Request, status: CommentStatus):
    _project_dir(project_id)
    async with _vault_write_lock():
        comments = _load_comments(project_id)
        comment = _find_comment(comments, comment_id)
        _update_status(comment, status, _author(request))
        _save_comments(project_id, comments)
    return _public_comment(project_id, comment)


@router.post("/{project_id}/{comment_id}/resolve")
async def resolve_comment(project_id: str, comment_id: str, request: Request):
    return await _set_comment_status(project_id, comment_id, request, "resolved")


@router.post("/{project_id}/{comment_id}/reopen")
async def reopen_comment(project_id: str, comment_id: str, request: Request):
    return await _set_comment_status(project_id, comment_id, request, "reopened")
