"""Protected HTTP Skill surface for external AI director agents.

This router is intentionally a thin adapter over the existing director and
production-canvas APIs. It adds bearer-token authorization, project summaries,
task views, and durable idempotency for mutating requests without exposing
private request snapshots from the job ledger.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from api import routes_canvas, routes_director
from core.logic.job_ledger import list_jobs


_SKILL_LOCKS: dict[str, asyncio.Lock] = {}
_IDEMPOTENCY_FILENAME = ".director-skill-idempotency.json"
_ACTIVE_JOB_STATUSES = {"pending", "queued", "running", "processing", "paused"}


class SkillJob(BaseModel):
    job_type: str
    job_id: str
    project_id: str | None = None
    status: str
    created_at: str = ""
    updated_at: str = ""
    state: Any = None
    result_snapshot: Any = None
    error: str | None = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class SkillJobsResponse(BaseModel):
    project_id: str
    total: int
    jobs: List[SkillJob]


class SkillProjectSummary(BaseModel):
    project_id: str
    scene_count: int
    shot_count: int
    asset_count: int
    timeline_present: bool
    canvas_node_count: int
    director_session_count: int
    latest_session_id: str | None = None
    active_job_count: int
    job_count: int
    recent_jobs: List[SkillJob]


def _require_skill_token(authorization: str | None) -> None:
    expected = os.getenv("DIRECTOR_SKILL_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Director skill token is not configured")
    scheme, _, provided = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not provided or not hmac.compare_digest(provided.strip(), expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid director skill token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _skill_auth(authorization: str | None = Header(default=None)) -> None:
    _require_skill_token(authorization)


router = APIRouter(dependencies=[Depends(_skill_auth)])


def _project_dir(project_id: str) -> Path:
    return routes_director._project_dir(project_id)


def _skill_lock(project_id: str) -> asyncio.Lock:
    return _SKILL_LOCKS.setdefault(project_id, asyncio.Lock())


def _validate_idempotency_key(value: str | None) -> str:
    if not value or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
        raise HTTPException(status_code=400, detail="A valid Idempotency-Key header is required")
    return value


def _request_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _load_idempotency(project_id: str) -> dict[str, Any]:
    path = _project_dir(project_id) / _IDEMPOTENCY_FILENAME
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Director skill idempotency state is invalid") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="Director skill idempotency state is invalid")
    return payload


def _save_idempotency(project_id: str, records: dict[str, Any]) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / _IDEMPOTENCY_FILENAME
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=".director-skill-idempotency-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(records, temporary_file, ensure_ascii=False, indent=2, default=str)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save director skill idempotency state") from exc


async def _run_idempotent(
    project_id: str,
    operation: str,
    idempotency_key: str | None,
    request_payload: Any,
    operation_fn: Callable[[], Awaitable[Any]],
) -> Any:
    key = _validate_idempotency_key(idempotency_key)
    _project_dir(project_id)
    record_key = f"{operation}:{key}"
    request_hash = _request_hash(request_payload)
    async with _skill_lock(project_id):
        records = _load_idempotency(project_id)
        previous = records.get(record_key)
        if previous is not None:
            if not isinstance(previous, dict) or previous.get("request_hash") != request_hash:
                raise HTTPException(status_code=409, detail="Idempotency-Key was already used with a different request")
            return previous.get("response")
        result = await operation_fn()
        response = result.model_dump(mode="json") if isinstance(result, BaseModel) else jsonable_encoder(result)
        records[record_key] = {
            "request_hash": request_hash,
            "response": response,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        if len(records) > 500:
            retained = sorted(
                records.items(),
                key=lambda item: item[1].get("created_at", "") if isinstance(item[1], dict) else "",
                reverse=True,
            )[:500]
            records = dict(retained)
        _save_idempotency(project_id, records)
        return response


def _job_view(job: dict[str, Any]) -> SkillJob:
    metadata = job.get("metadata")
    return SkillJob(
        job_type=str(job.get("job_type", "")),
        job_id=str(job.get("job_id", "")),
        project_id=job.get("project_id"),
        status=str(job.get("status", "")),
        created_at=str(job.get("created_at", "")),
        updated_at=str(job.get("updated_at", "")),
        state=job.get("state"),
        result_snapshot=job.get("result_snapshot"),
        error=job.get("error"),
        metadata=metadata if isinstance(metadata, dict) else {},
    )


def _project_jobs(project_id: str) -> list[SkillJob]:
    return [_job_view(job) for job in list_jobs(project_id=project_id)]


@router.get("/{project_id}/summary", response_model=SkillProjectSummary)
async def get_skill_project_summary(project_id: str):
    project_dir = _project_dir(project_id)
    sessions = routes_director._load_sessions(project_id)
    canvas = await routes_canvas.get_canvas_state(project_id)
    jobs = _project_jobs(project_id)
    latest_session = max(sessions, key=lambda item: item.updated_at or item.created_at, default=None)
    return SkillProjectSummary(
        project_id=project_id,
        scene_count=len(routes_director._load_project_list(project_id, "scenes.json")),
        shot_count=len(routes_director._load_project_list(project_id, "shots.json")),
        asset_count=len(routes_director._load_project_list(project_id, "assets.json")),
        timeline_present=(project_dir / "timeline.json").exists(),
        canvas_node_count=len(canvas.graph.nodes),
        director_session_count=len(sessions),
        latest_session_id=latest_session.id if latest_session else None,
        active_job_count=sum(job.status in _ACTIVE_JOB_STATUSES for job in jobs),
        job_count=len(jobs),
        recent_jobs=jobs[:20],
    )


@router.get("/{project_id}/jobs", response_model=SkillJobsResponse)
async def list_skill_jobs(
    project_id: str,
    status: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
):
    _project_dir(project_id)
    jobs = _project_jobs(project_id)
    if status:
        jobs = [job for job in jobs if job.status == status]
    return SkillJobsResponse(project_id=project_id, total=len(jobs), jobs=jobs[:limit])


@router.post("/{project_id}/sessions", response_model=routes_director.DirectorSession, status_code=201)
async def create_skill_session(
    project_id: str,
    request: routes_director.DirectorSessionCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return await _run_idempotent(
        project_id,
        "session:create",
        idempotency_key,
        request.model_dump(mode="json"),
        lambda: routes_director.create_director_session(project_id, request),
    )


@router.post(
    "/{project_id}/sessions/{session_id}/creative-plans",
    response_model=routes_director.DirectorSession,
    status_code=201,
)
async def create_skill_creative_plan(
    project_id: str,
    session_id: str,
    request: routes_director.CreativePlanRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return await _run_idempotent(
        project_id,
        "creative-plan:create",
        idempotency_key,
        {"session_id": session_id, **request.model_dump(mode="json")},
        lambda: routes_director.create_creative_plan(project_id, session_id, request),
    )


@router.post(
    "/{project_id}/nodes/{node_id}/run",
    response_model=routes_canvas.NodeRunResponse,
    status_code=202,
)
async def run_skill_node(
    project_id: str,
    node_id: str,
    request: routes_canvas.NodeRunRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return await _run_idempotent(
        project_id,
        "node:run",
        idempotency_key,
        {"node_id": node_id, **request.model_dump(mode="json")},
        lambda: routes_canvas.run_production_node(project_id, node_id, request),
    )
