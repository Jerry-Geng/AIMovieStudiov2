"""Project metadata snapshots, comparisons, audit events and cost rollups."""

from __future__ import annotations

from typing import Any, Optional
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from api.routes_shots import _vault_write_lock
from core.logic.job_ledger import list_jobs
from core import project_history


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
LEDGER_DIR = Path(__file__).resolve().parents[1] / ".state" / "job_ledger"


class SnapshotCreateRequest(BaseModel):
    label: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=10_000)


class SnapshotRestoreRequest(BaseModel):
    expected_state_hash: Optional[str] = Field(default=None, min_length=16, max_length=128)


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _actor(request: Request) -> Optional[dict[str, Any]]:
    return getattr(request.state, "auth_user", None)


def _history_error(exc: project_history.ProjectHistoryError) -> HTTPException:
    message = str(exc)
    if "not found" in message.lower():
        return HTTPException(status_code=404, detail=message)
    if "changed" in message.lower():
        return HTTPException(status_code=409, detail=message)
    return HTTPException(status_code=422, detail=message)


@router.get("/{project_id}/snapshots")
async def list_project_snapshots(project_id: str):
    project_dir = _project_dir(project_id)
    return {
        "project_id": project_id,
        "snapshots": project_history.list_snapshots(project_dir),
        "current_state_hash": project_history.metadata_manifest(project_dir)["state_hash"],
        "media_policy": "metadata_only",
    }


@router.post("/{project_id}/snapshots", status_code=201)
async def create_project_snapshot(project_id: str, request: Request, body: SnapshotCreateRequest):
    project_dir = _project_dir(project_id)
    try:
        async with _vault_write_lock():
            snapshot = project_history.create_snapshot(
                project_dir, label=body.label, note=body.note, actor=_actor(request),
            )
            project_history.record_audit_event(
                project_dir, action="snapshot.create", method="POST",
                path=f"/api/project-history/{project_id}/snapshots", resource_type="snapshot",
                resource_id=snapshot["id"], actor=_actor(request),
                metadata={"state_hash": snapshot["state_hash"], "media_policy": "metadata_only"},
            )
    except project_history.ProjectHistoryError as exc:
        raise _history_error(exc) from exc
    return snapshot


@router.get("/{project_id}/snapshots/{snapshot_id}")
async def get_project_snapshot(project_id: str, snapshot_id: str):
    project_dir = _project_dir(project_id)
    try:
        snapshots = [item for item in project_history.list_snapshots(project_dir) if item.get("id") == snapshot_id]
    except project_history.ProjectHistoryError as exc:
        raise _history_error(exc) from exc
    if not snapshots:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return snapshots[0]


@router.get("/{project_id}/snapshots/{snapshot_id}/compare")
async def compare_project_snapshot(project_id: str, snapshot_id: str):
    project_dir = _project_dir(project_id)
    try:
        return project_history.compare_snapshot(project_dir, snapshot_id)
    except project_history.ProjectHistoryError as exc:
        raise _history_error(exc) from exc


@router.post("/{project_id}/snapshots/{snapshot_id}/restore")
async def restore_project_snapshot(project_id: str, snapshot_id: str, request: Request, body: SnapshotRestoreRequest):
    project_dir = _project_dir(project_id)
    try:
        async with _vault_write_lock():
            result = project_history.restore_snapshot(
                project_dir, snapshot_id, expected_state_hash=body.expected_state_hash, actor=_actor(request),
            )
            project_history.record_audit_event(
                project_dir, action="snapshot.restore", method="POST",
                path=f"/api/project-history/{project_id}/snapshots/{snapshot_id}/restore",
                resource_type="snapshot", resource_id=snapshot_id, actor=_actor(request),
                metadata={
                    "safety_snapshot_id": result["safety_snapshot"]["id"],
                    "restored_files": len(result["restored_files"]),
                    "media_policy": "metadata_only",
                },
            )
    except project_history.ProjectHistoryError as exc:
        raise _history_error(exc) from exc
    return result


@router.get("/{project_id}/audit")
async def list_project_audit(
    project_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    action: Optional[str] = Query(default=None, max_length=128),
):
    project_dir = _project_dir(project_id)
    try:
        events = project_history.list_audit_events(project_dir, limit=limit, action=action)
    except project_history.ProjectHistoryError as exc:
        raise _history_error(exc) from exc
    return {"project_id": project_id, "events": events}


def _nested_number(value: Any, keys: tuple[str, ...]) -> Optional[float]:
    if not isinstance(value, dict):
        return None
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
            return float(candidate)
    return None


def _cost_row(record: dict[str, Any]) -> dict[str, Any]:
    request_snapshot = record.get("request_snapshot") if isinstance(record.get("request_snapshot"), dict) else {}
    result_snapshot = record.get("result_snapshot") if isinstance(record.get("result_snapshot"), dict) else {}
    metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    estimate = request_snapshot.get("resource_estimate") or metadata.get("resource_estimate")
    actual = result_snapshot.get("resource_actual") or metadata.get("resource_actual")
    estimate = estimate if isinstance(estimate, dict) else None
    actual = actual if isinstance(actual, dict) else None
    cost = (actual or estimate or {}).get("cost") if isinstance(actual or estimate, dict) else None
    if not isinstance(cost, dict):
        cost = None
    return {
        "job_type": record.get("job_type"),
        "job_id": record.get("job_id"),
        "status": record.get("status"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "estimate": estimate,
        "actual": actual,
        "wall_clock_seconds": _nested_number(actual or estimate, ("wall_clock_seconds", "duration_seconds")),
        "compute_seconds": _nested_number(actual or estimate, ("compute_seconds", "resource_seconds")),
        "cost": cost,
    }


@router.get("/{project_id}/costs")
async def project_costs(project_id: str):
    _project_dir(project_id)
    rows = [_cost_row(record) for record in list_jobs(project_id=project_id, root=LEDGER_DIR)]
    totals = {
        "jobs": len(rows),
        "completed": sum(row["status"] in {"completed", "succeeded"} for row in rows),
        "failed": sum(row["status"] == "failed" for row in rows),
        "wall_clock_seconds": sum(row["wall_clock_seconds"] or 0 for row in rows),
        "compute_seconds": sum(row["compute_seconds"] or 0 for row in rows),
    }
    return {"project_id": project_id, "totals": totals, "jobs": rows}
