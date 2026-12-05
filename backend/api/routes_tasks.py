"""Unified project task center backed by the durable job ledger."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Literal

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field

from api import routes_canvas, routes_queues
from core.logic.job_ledger import list_jobs
from core.security import redact_sensitive


router = APIRouter()
LEDGER_DIR = Path(__file__).resolve().parents[1] / ".state" / "job_ledger"

ACTIVE_STATUSES = {"pending", "queued", "running", "processing", "paused"}
JOB_LABELS = {
    "image": "图片生成",
    "video": "视频生成",
    "audio": "音频生成",
    "scene_queue": "场景队列",
    "project_queue": "项目队列",
    "production_node": "画布运行",
    "timeline_render": "时间线渲染",
    "export": "项目导出",
}

_SENSITIVE_ERROR_PATTERNS = (
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer <redacted>"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|api[_-]?token|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|secret|password|authorization|cookie)\b\s*(?:=|:)\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1=<redacted>",
    ),
)


class TaskSource(BaseModel):
    stage: str
    scene_id: str | None = None
    shot_id: str | None = None
    node_id: str | None = None


class TaskItem(BaseModel):
    task_id: str
    job_type: str
    label: str
    status: str
    progress: int | None = Field(default=None, ge=0, le=100)
    model_id: str | None = None
    scene_id: str | None = None
    shot_id: str | None = None
    created_at: str = ""
    updated_at: str = ""
    error: str | None = None
    actions: list[str] = Field(default_factory=list)
    source: TaskSource
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskCenterResponse(BaseModel):
    project_id: str
    total: int
    active_count: int
    tasks: list[TaskItem]


class TaskControlRequest(BaseModel):
    action: Literal["pause", "resume", "retry", "cancel"]


class TaskControlResponse(BaseModel):
    action: str
    task: TaskItem
    result: Any = None


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid timestamp: {value}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _first_value(containers: list[dict[str, Any]], *keys: str) -> Any:
    for container in containers:
        for key in keys:
            value = container.get(key)
            if value not in (None, ""):
                return value
        nested = container.get("request")
        if isinstance(nested, dict):
            for key in keys:
                value = nested.get(key)
                if value not in (None, ""):
                    return value
    return None


def _containers(record: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item for item in (
            record.get("metadata"),
            record.get("state"),
            record.get("request_snapshot"),
            record.get("result_snapshot"),
        ) if isinstance(item, dict)
    ]


def _int_progress(record: dict[str, Any], containers: list[dict[str, Any]], status: str) -> int | None:
    raw = _first_value(containers, "progress", "percent", "percentage")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return max(0, min(100, int(raw)))
    state = record.get("state") if isinstance(record.get("state"), dict) else {}
    shot_ids = state.get("shotIds")
    completed_ids = state.get("completedShotIds")
    if isinstance(shot_ids, list) and shot_ids:
        completed = len(completed_ids) if isinstance(completed_ids, list) else 0
        return max(0, min(100, round(completed * 100 / len(shot_ids))))
    if status in {"succeeded", "success", "completed", "done"}:
        return 100
    return None


def _task_actions(job_type: str, status: str, record: dict[str, Any]) -> list[str]:
    state = record.get("state") if isinstance(record.get("state"), dict) else {}
    if job_type == "production_node":
        if status in {"queued", "running"}:
            return ["pause", "cancel"]
        if status == "paused":
            return ["resume", "cancel"]
        if status in {"failed", "cancelled", "skipped"}:
            return ["retry"]
        return []
    if job_type in {"scene_queue", "project_queue"}:
        if status == "running":
            return ["pause"]
        if status == "paused":
            return ["resume"]
        failed = bool(state.get("failedShots")) or any(
            isinstance(item, dict) and item.get("status") == "failed"
            for item in state.get("scenes", []) if isinstance(state.get("scenes"), list)
        )
        if status == "failed" or (status == "completed" and failed):
            return ["retry"]
    return []


def _source_for(job_type: str, scene_id: str | None, shot_id: str | None, node_id: str | None) -> TaskSource:
    if job_type == "production_node":
        stage = "canvas"
    elif job_type == "timeline_render":
        stage = "timeline"
    elif job_type == "export":
        stage = "delivery"
    else:
        stage = "generate"
    return TaskSource(stage=stage, scene_id=scene_id, shot_id=shot_id, node_id=node_id)


def _safe_metadata(containers: list[dict[str, Any]], job_type: str) -> dict[str, Any]:
    keys = ("attempt", "node_kind", "batchId", "kind", "resolution", "activeModelId", "originalModelId")
    metadata = {key: value for container in containers for key in keys if (value := container.get(key)) is not None}
    metadata["job_type"] = job_type
    return redact_sensitive(metadata)


def _safe_error(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = redact_sensitive(value)
    if not isinstance(cleaned, str):
        cleaned = str(cleaned)
    for pattern, replacement in _SENSITIVE_ERROR_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned[:2_000]


def _task_view(record: dict[str, Any]) -> TaskItem:
    job_type = str(record.get("job_type") or "unknown")
    status = str(record.get("status") or "unknown")
    containers = _containers(record)
    scene_id = _first_value(containers, "scene_id", "sceneId")
    shot_id = _first_value(containers, "shot_id", "shotId")
    node_id = _first_value(containers, "node_id", "nodeId")
    model_id = _first_value(containers, "model_id", "modelId", "activeModelId")
    safe_error = _safe_error(record.get("error"))
    return TaskItem(
        task_id=f"{job_type}:{record.get('job_id')}",
        job_type=job_type,
        label=JOB_LABELS.get(job_type, job_type),
        status=status,
        progress=_int_progress(record, containers, status),
        model_id=str(model_id) if model_id is not None else None,
        scene_id=str(scene_id) if scene_id is not None else None,
        shot_id=str(shot_id) if shot_id is not None else None,
        created_at=str(record.get("created_at") or ""),
        updated_at=str(record.get("updated_at") or ""),
        error=safe_error,
        actions=_task_actions(job_type, status, record),
        source=_source_for(
            job_type,
            str(scene_id) if scene_id is not None else None,
            str(shot_id) if shot_id is not None else None,
            str(node_id) if node_id is not None else None,
        ),
        metadata=_safe_metadata(containers, job_type),
    )


def _records_for(project_id: str) -> list[dict[str, Any]]:
    return list_jobs(project_id=project_id, root=LEDGER_DIR)


def _record_for(project_id: str, job_type: str, job_id: str) -> dict[str, Any]:
    record = next((item for item in _records_for(project_id)
                   if item.get("job_type") == job_type and item.get("job_id") == job_id), None)
    if record is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return record


@router.get("/{project_id}", response_model=TaskCenterResponse)
async def list_project_tasks(
    project_id: str,
    status: str | None = Query(default=None, max_length=64),
    job_type: str | None = Query(default=None, max_length=64),
    scene_id: str | None = Query(default=None, max_length=256),
    shot_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=200, ge=1, le=500),
):
    after = _parse_timestamp(updated_after)
    tasks: list[TaskItem] = []
    for record in _records_for(project_id):
        task = _task_view(record)
        if status and task.status != status:
            continue
        if job_type and task.job_type != job_type:
            continue
        if scene_id and task.scene_id != scene_id:
            continue
        if shot_id and task.shot_id != shot_id:
            continue
        if after:
            updated = _parse_timestamp(task.updated_at)
            if updated is None or updated < after:
                continue
        tasks.append(task)
        if len(tasks) >= limit:
            break
    return TaskCenterResponse(
        project_id=project_id,
        total=len(tasks),
        active_count=sum(task.status in ACTIVE_STATUSES for task in tasks),
        tasks=tasks,
    )


@router.post("/{project_id}/{job_type}/{job_id}/control", response_model=TaskControlResponse)
async def control_project_task(
    project_id: str,
    job_type: str,
    job_id: str,
    request: TaskControlRequest = Body(...),
):
    record = _record_for(project_id, job_type, job_id)
    action = request.action
    result: Any
    if job_type == "production_node":
        mapped_action = "stop" if action == "cancel" else action
        if mapped_action not in {"pause", "resume", "stop", "retry"}:
            raise HTTPException(status_code=409, detail="This task action is not supported")
        result = await routes_canvas.control_production_node_run(project_id, job_id, mapped_action)
    elif job_type in {"scene_queue", "project_queue"}:
        state = record.get("state") if isinstance(record.get("state"), dict) else {}
        kind = state.get("kind")
        if not isinstance(kind, str) or kind not in {"frame", "video"}:
            raise HTTPException(status_code=409, detail="Queue task has no supported kind")
        if job_type == "scene_queue":
            scene_id = state.get("sceneId")
            if not isinstance(scene_id, str) or not scene_id:
                raise HTTPException(status_code=409, detail="Scene queue task has no scene id")
            if action == "pause":
                result = await routes_queues.pause_scene_queue(project_id, scene_id, kind)
            elif action == "resume":
                result = await routes_queues.resume_scene_queue(project_id, scene_id, kind)
            elif action == "retry":
                result = await routes_queues.retry_scene_queue(project_id, scene_id, kind)
            else:
                raise HTTPException(status_code=409, detail="Queue cancellation is not supported")
        else:
            if action == "pause":
                result = await routes_queues.pause_project_queue(project_id, kind)
            elif action == "resume":
                result = await routes_queues.resume_project_queue(project_id, kind)
            elif action == "retry":
                result = await routes_queues.retry_project_queue(project_id, kind)
            else:
                raise HTTPException(status_code=409, detail="Queue cancellation is not supported")
    else:
        raise HTTPException(status_code=409, detail="This task type has no control endpoint")
    updated = _record_for(project_id, job_type, job_id)
    return TaskControlResponse(action=action, task=_task_view(updated), result=result)
