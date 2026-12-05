"""Project usage, resource and storage statistics from structured metadata."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Query

from core.logic.job_ledger import list_jobs


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
LEDGER_DIR = Path(__file__).resolve().parents[1] / ".state" / "job_ledger"

_COMPLETED = {"completed", "succeeded", "success", "done"}
_FAILED = {"failed", "error", "cancelled", "canceled"}
_MEDIA_CATEGORIES = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image",
    ".mp4": "video", ".mov": "video", ".webm": "video", ".mkv": "video",
    ".mp3": "audio", ".wav": "audio", ".flac": "audio", ".m4a": "audio", ".ogg": "audio",
}


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _read_json(project_dir: Path, filename: str, default: Any) -> Any:
    path = project_dir / filename
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return default
    return value


def _records(value: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict) and isinstance(value.get(key), list):
        return [item for item in value[key] if isinstance(item, dict)]
    return []


def _lookup(payloads: list[Any], names: tuple[str, ...]) -> Any:
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for name in names:
            value = payload.get(name)
            if value is not None and value != "":
                return value
    return None


def _nested_dict(payloads: list[Any], names: tuple[str, ...]) -> Optional[dict[str, Any]]:
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for name in names:
            value = payload.get(name)
            if isinstance(value, dict):
                return value
    return None


def _number(payload: Optional[dict[str, Any]], names: tuple[str, ...]) -> Optional[float]:
    if not isinstance(payload, dict):
        return None
    for name in names:
        value = payload.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _cost(payload: Optional[dict[str, Any]]) -> Optional[float]:
    if not isinstance(payload, dict):
        return None
    direct = _number(payload, ("estimated_cost", "actual_cost", "amount", "value"))
    if direct is not None:
        return direct
    nested = payload.get("cost")
    return _number(nested, ("amount", "value"))


def _job_modality(job_type: str, request: dict[str, Any], estimate: Optional[dict[str, Any]]) -> str:
    declared = (estimate or {}).get("modality")
    if isinstance(declared, str) and declared:
        return declared
    kind = _lookup([request], ("kind",))
    if job_type in {"image", "video", "audio"}:
        return job_type
    if job_type in {"scene_queue", "project_queue"}:
        return "image" if kind == "frame" else "video" if kind == "video" else "unknown"
    node_kind = str(_lookup([request], ("node_kind", "nodeKind")) or "").lower()
    for modality in ("image", "video", "audio"):
        if modality in node_kind:
            return modality
    return "unknown"


def _job_row(record: dict[str, Any], shot_to_scene: dict[str, str], scene_names: dict[str, str]) -> dict[str, Any]:
    request_snapshot = record.get("request_snapshot") if isinstance(record.get("request_snapshot"), dict) else {}
    state = record.get("state") if isinstance(record.get("state"), dict) else {}
    result_snapshot = record.get("result_snapshot") if isinstance(record.get("result_snapshot"), dict) else {}
    metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    request = request_snapshot.get("request") if isinstance(request_snapshot.get("request"), dict) else {}
    result_metadata = result_snapshot.get("metadata") if isinstance(result_snapshot.get("metadata"), dict) else {}
    payloads = [request_snapshot, request, state, metadata, result_snapshot]
    estimate = _nested_dict(
        [record, request_snapshot, request, metadata, result_snapshot, result_metadata],
        ("resource_estimate",),
    )
    actual = _nested_dict(
        [record, result_snapshot, result_metadata, metadata],
        ("resource_actual",),
    )
    shot_id_value = _lookup(payloads, ("shot_id", "shotId"))
    shot_id = str(shot_id_value) if shot_id_value else None
    scene_id_value = _lookup(payloads, ("scene_id", "sceneId"))
    scene_id = str(scene_id_value) if scene_id_value else (shot_to_scene.get(shot_id) if shot_id else None)
    actor = record.get("actor") if isinstance(record.get("actor"), dict) else {}
    user_id = str(actor.get("id") or "local")
    username = str(actor.get("username") or "Local User")
    model_id = _lookup([estimate or {}, request_snapshot, request, state, metadata], ("model_id", "modelId", "generator", "driver_id"))
    model_id = str(model_id or "unknown")
    modality = _job_modality(str(record.get("job_type") or "unknown"), request_snapshot | state, estimate)
    estimated_cost = _cost(estimate)
    actual_cost = _cost(actual)
    return {
        "task_id": f"{record.get('job_type', 'unknown')}:{record.get('job_id', 'unknown')}",
        "job_type": str(record.get("job_type") or "unknown"),
        "job_id": str(record.get("job_id") or "unknown"),
        "status": str(record.get("status") or "unknown"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "model_id": model_id,
        "modality": modality,
        "user": {"id": user_id, "username": username},
        "scene_id": scene_id,
        "scene_name": scene_names.get(scene_id, scene_id or "未归属场景"),
        "shot_id": shot_id,
        "estimated_wall_seconds": _number(estimate, ("estimated_wall_seconds", "wall_clock_seconds")),
        "actual_wall_seconds": _number(actual, ("elapsed_seconds", "duration_seconds", "wall_clock_seconds")),
        "estimated_compute_seconds": _number(estimate, ("estimated_compute_seconds", "compute_seconds", "resource_seconds")),
        "actual_compute_seconds": _number(actual, ("compute_seconds", "resource_seconds")),
        "estimated_vram_gb": _number(estimate, ("estimated_vram_gb", "vram_gb")),
        "actual_vram_gb": _number(actual, ("peak_vram_gb", "actual_vram_gb", "vram_gb")),
        "estimated_cost": estimated_cost,
        "actual_cost": actual_cost,
        "cost_currency": (actual or estimate or {}).get("cost_currency") if isinstance(actual or estimate, dict) else None,
        "output_count": _number(actual, ("output_count",)),
    }


def _metric() -> dict[str, Any]:
    return {
        "jobs": 0, "completed": 0, "failed": 0, "running": 0,
        "estimated_wall_seconds": 0.0, "actual_wall_seconds": 0.0,
        "estimated_compute_seconds": 0.0, "actual_compute_seconds": 0.0,
        "estimated_cost": 0.0, "actual_cost": 0.0,
        "estimated_cost_available": 0, "actual_cost_available": 0,
    }


def _add_metric(metric: dict[str, Any], row: dict[str, Any]) -> None:
    metric["jobs"] += 1
    status = row["status"].lower()
    if status in _COMPLETED:
        metric["completed"] += 1
    elif status in _FAILED:
        metric["failed"] += 1
    else:
        metric["running"] += 1
    for field in ("estimated_wall_seconds", "actual_wall_seconds", "estimated_compute_seconds", "actual_compute_seconds"):
        metric[field] += row[field] or 0.0
    if row["estimated_cost"] is not None:
        metric["estimated_cost"] += row["estimated_cost"]
        metric["estimated_cost_available"] += 1
    if row["actual_cost"] is not None:
        metric["actual_cost"] += row["actual_cost"]
        metric["actual_cost_available"] += 1


def _aggregate(rows: list[dict[str, Any]], key: Callable[[dict[str, Any]], str], label: Callable[[dict[str, Any]], dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        group_key = key(row)
        if group_key not in grouped:
            grouped[group_key] = {**label(row), **_metric()}
        _add_metric(grouped[group_key], row)
    return sorted(grouped.values(), key=lambda item: (-item["jobs"], str(item.get("label") or item.get("id") or "")))


def _storage_usage(project_dir: Path) -> dict[str, Any]:
    total_files = 0
    total_bytes = 0
    by_extension: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "bytes": 0})
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "bytes": 0})
    for directory, directories, filenames in os.walk(project_dir, followlinks=False):
        directory_path = Path(directory)
        directories[:] = [name for name in directories if name not in {".history", ".sync"} and not (directory_path / name).is_symlink()]
        for filename in filenames:
            path = directory_path / filename
            if path.is_symlink() or not path.is_file():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            extension = path.suffix.lower() or "[none]"
            category = _MEDIA_CATEGORIES.get(extension, "metadata")
            total_files += 1
            total_bytes += size
            by_extension[extension]["files"] += 1
            by_extension[extension]["bytes"] += size
            by_category[category]["files"] += 1
            by_category[category]["bytes"] += size
    return {
        "files": total_files,
        "bytes": total_bytes,
        "by_extension": [{"extension": key, **value} for key, value in sorted(by_extension.items())],
        "by_category": [{"category": key, **value} for key, value in sorted(by_category.items())],
        "media_content_policy": "metadata_only_stat",
    }


@router.get("/{project_id}")
async def project_usage(
    project_id: str,
    task_limit: int = Query(default=200, ge=1, le=5000),
    include_storage: bool = Query(default=True),
):
    project_dir = _project_dir(project_id)
    scenes = _records(_read_json(project_dir, "scenes.json", []), "scenes")
    shots = _records(_read_json(project_dir, "shots.json", []), "shots")
    scene_names = {
        str(scene.get("id")): str(scene.get("name") or scene.get("title") or scene.get("id"))
        for scene in scenes if scene.get("id")
    }
    shot_to_scene = {
        str(shot.get("id")): str(shot.get("scene_id"))
        for shot in shots if shot.get("id") and shot.get("scene_id")
    }
    rows = [_job_row(record, shot_to_scene, scene_names) for record in list_jobs(project_id=project_id, root=LEDGER_DIR)]
    totals = _metric()
    for row in rows:
        _add_metric(totals, row)
    tasks = sorted(rows, key=lambda item: item.get("updated_at") or "", reverse=True)[:task_limit]
    response = {
        "project_id": project_id,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "job_ledger_and_project_metadata",
        "totals": totals,
        "by_model": _aggregate(rows, lambda row: row["model_id"], lambda row: {"id": row["model_id"], "label": row["model_id"], "modality": row["modality"]}),
        "by_user": _aggregate(rows, lambda row: row["user"]["id"], lambda row: {"id": row["user"]["id"], "label": row["user"]["username"], "username": row["user"]["username"]}),
        "by_scene": _aggregate(rows, lambda row: row["scene_id"] or "unassigned", lambda row: {"id": row["scene_id"] or "unassigned", "label": row["scene_name"]}),
        "by_shot": _aggregate(rows, lambda row: row["shot_id"] or "unassigned", lambda row: {"id": row["shot_id"] or "unassigned", "label": row["shot_id"] or "未归属镜头"}),
        "tasks": tasks,
        "task_count": len(rows),
    }
    if include_storage:
        response["storage"] = _storage_usage(project_dir)
    return response
