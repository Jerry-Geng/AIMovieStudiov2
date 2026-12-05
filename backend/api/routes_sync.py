"""Controlled local/NAS material synchronization with conflict plans.

The API never deletes a source or target file.  A scan computes hashes and a
later apply request explicitly chooses a copy direction for each path.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
MAX_SCAN_FILES = 20_000
HASH_CHUNK_SIZE = 1024 * 1024

SyncDirection = Literal["source_to_target", "target_to_source", "bidirectional"]
SyncResolution = Literal["source_to_target", "target_to_source", "skip"]


class SyncMappingCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_root: str = Field(min_length=1, max_length=4096)
    target_root: str = Field(min_length=1, max_length=4096)
    direction: SyncDirection = "bidirectional"
    include_globs: list[str] = Field(default_factory=lambda: ["**"], max_length=100)
    exclude_globs: list[str] = Field(default_factory=list, max_length=100)
    enabled: bool = True

    @field_validator("name", "source_root", "target_root")
    @classmethod
    def clean_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("sync mapping fields cannot contain a NUL byte")
        return value.strip()


class SyncMappingUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    direction: Optional[SyncDirection] = None
    include_globs: Optional[list[str]] = Field(default=None, max_length=100)
    exclude_globs: Optional[list[str]] = Field(default=None, max_length=100)
    enabled: Optional[bool] = None


class SyncResolutionRequest(BaseModel):
    relative_path: str = Field(min_length=1, max_length=4096)
    resolution: SyncResolution


class SyncApplyRequest(BaseModel):
    scan_id: str = Field(min_length=1, max_length=128)
    resolutions: list[SyncResolutionRequest] = Field(default_factory=list, max_length=20_000)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def _mapping_dir(project_dir: Path, mapping_id: str) -> Path:
    _safe_id(mapping_id, "mapping id")
    return project_dir / ".sync" / mapping_id


def _mapping_file(project_dir: Path) -> Path:
    return project_dir / "sync_mappings.json"


def _load_mappings(project_dir: Path) -> list[dict[str, Any]]:
    path = _mapping_file(project_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read sync mappings: {exc}") from exc
    values = payload.get("mappings", []) if isinstance(payload, dict) else payload
    if not isinstance(values, list):
        raise HTTPException(status_code=500, detail="sync mappings must contain a list")
    return [item for item in values if isinstance(item, dict)]


def _save_mappings(project_dir: Path, mappings: list[dict[str, Any]]) -> None:
    path = _mapping_file(project_dir)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"version": 1, "mappings": mappings}, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _find_mapping(project_dir: Path, mapping_id: str) -> dict[str, Any]:
    mapping = next((item for item in _load_mappings(project_dir) if item.get("id") == mapping_id), None)
    if not mapping:
        raise HTTPException(status_code=404, detail="Sync mapping not found")
    return mapping


def _absolute_root(value: str, label: str, require_exists: bool = False) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise HTTPException(status_code=422, detail=f"{label} must be an absolute path")
    resolved = path.resolve(strict=False)
    if require_exists and not resolved.is_dir():
        raise HTTPException(status_code=404, detail=f"{label} directory not found")
    return resolved


def _validate_roots(source_value: str, target_value: str, require_source: bool = True) -> tuple[Path, Path]:
    source = _absolute_root(source_value, "source_root", require_source)
    target = _absolute_root(target_value, "target_root", False)
    if source == target:
        raise HTTPException(status_code=422, detail="source_root and target_root must differ")
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise HTTPException(status_code=422, detail="source_root and target_root cannot be nested")
    return source, target


def _matches(relative: str, mapping: dict[str, Any]) -> bool:
    include = mapping.get("include_globs") or ["**"]
    exclude = mapping.get("exclude_globs") or []
    included = any(fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(relative, pattern.lstrip("./")) for pattern in include)
    excluded = any(fnmatch.fnmatch(relative, pattern) for pattern in exclude)
    return included and not excluded


def _walk_files(root: Path, mapping: dict[str, Any]) -> dict[str, Path]:
    if not root.exists():
        return {}
    result: dict[str, Path] = {}
    for directory, directories, filenames in os.walk(root, followlinks=False):
        directory_path = Path(directory)
        directories[:] = [name for name in directories if not (directory_path / name).is_symlink()]
        for filename in filenames:
            path = directory_path / filename
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            if not _matches(relative, mapping):
                continue
            if len(result) >= MAX_SCAN_FILES:
                raise HTTPException(status_code=413, detail=f"Sync scan exceeds {MAX_SCAN_FILES} files")
            result[relative] = path
    return result


def _fingerprint(path: Optional[Path]) -> Optional[dict[str, Any]]:
    if not path or not path.is_file() or path.is_symlink():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest.hexdigest()}


def _load_state(project_dir: Path, mapping_id: str) -> dict[str, Any]:
    path = _mapping_dir(project_dir, mapping_id) / "state.json"
    if not path.exists():
        return {"version": 1, "paths": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read sync state: {exc}") from exc
    return payload if isinstance(payload, dict) else {"version": 1, "paths": {}}


def _save_state(project_dir: Path, mapping_id: str, state: dict[str, Any]) -> None:
    path = _mapping_dir(project_dir, mapping_id) / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _scan_path(project_dir: Path, mapping_id: str, scan_id: str) -> Path:
    _safe_id(scan_id, "scan id")
    return _mapping_dir(project_dir, mapping_id) / "scans" / f"{scan_id}.json"


def _load_scan(project_dir: Path, mapping_id: str, scan_id: str) -> dict[str, Any]:
    path = _scan_path(project_dir, mapping_id, scan_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Sync scan not found")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read sync scan: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="Sync scan is invalid")
    return payload


def _status_for_path(source: Optional[dict[str, Any]], target: Optional[dict[str, Any]], previous: Optional[dict[str, Any]], direction: str) -> tuple[str, Optional[str]]:
    source_hash = source.get("sha256") if source else None
    target_hash = target.get("sha256") if target else None
    if source_hash and target_hash and source_hash == target_hash:
        return "identical", "skip"
    if source_hash and not target_hash:
        return "source_only", "source_to_target" if direction != "target_to_source" else None
    if target_hash and not source_hash:
        return "target_only", "target_to_source" if direction != "source_to_target" else None
    if not source_hash and not target_hash:
        return "missing", None
    if not previous:
        return "conflict", None
    source_changed = source_hash != previous.get("source_sha256")
    target_changed = target_hash != previous.get("target_sha256")
    if source_changed and target_changed:
        return "conflict", None
    if source_changed:
        return "source_changed", "source_to_target" if direction != "target_to_source" else None
    if target_changed:
        return "target_changed", "target_to_source" if direction != "source_to_target" else None
    return "conflict", None


def _scan_mapping(project_dir: Path, mapping: dict[str, Any]) -> dict[str, Any]:
    source_root, target_root = _validate_roots(mapping["source_root"], mapping["target_root"], True)
    source_files = _walk_files(source_root, mapping)
    target_files = _walk_files(target_root, mapping)
    state = _load_state(project_dir, mapping["id"])
    previous = state.get("paths", {}) if isinstance(state.get("paths"), dict) else {}
    records = []
    for relative in sorted(set(source_files) | set(target_files)):
        source = _fingerprint(source_files.get(relative))
        target = _fingerprint(target_files.get(relative))
        status, recommended = _status_for_path(source, target, previous.get(relative), mapping["direction"])
        records.append({
            "relative_path": relative,
            "source": source,
            "target": target,
            "status": status,
            "recommended": recommended,
        })
    counts: dict[str, int] = {}
    for record in records:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    return {
        "version": 1,
        "scan_id": f"syncscan_{uuid.uuid4().hex[:12]}",
        "mapping_id": mapping["id"],
        "created_at": _now(),
        "source_root": str(source_root),
        "target_root": str(target_root),
        "direction": mapping["direction"],
        "counts": counts,
        "records": records,
        "delete_policy": "never",
    }


@router.get("/{project_id}/mappings")
async def list_sync_mappings(project_id: str):
    project_dir = _project_dir(project_id)
    return {"project_id": project_id, "mappings": _load_mappings(project_dir), "delete_policy": "never"}


@router.post("/{project_id}/mappings", status_code=201)
async def create_sync_mapping(project_id: str, body: SyncMappingCreateRequest):
    project_dir = _project_dir(project_id)
    _validate_roots(body.source_root, body.target_root, True)
    async with _vault_write_lock():
        mappings = _load_mappings(project_dir)
        source, target = _validate_roots(body.source_root, body.target_root, True)
        mapping = {
            "id": f"sync_{uuid.uuid4().hex[:12]}",
            "project_id": project_id,
            "name": body.name,
            "source_root": str(source),
            "target_root": str(target),
            "direction": body.direction,
            "include_globs": body.include_globs,
            "exclude_globs": body.exclude_globs,
            "enabled": body.enabled,
            "created_at": _now(),
            "updated_at": _now(),
        }
        mappings.append(mapping)
        _save_mappings(project_dir, mappings)
    return mapping


@router.put("/{project_id}/mappings/{mapping_id}")
async def update_sync_mapping(project_id: str, mapping_id: str, body: SyncMappingUpdateRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        mappings = _load_mappings(project_dir)
        mapping = next((item for item in mappings if item.get("id") == mapping_id), None)
        if not mapping:
            raise HTTPException(status_code=404, detail="Sync mapping not found")
        updates = body.model_dump(exclude_unset=True)
        if "name" in updates:
            mapping["name"] = updates["name"].strip()
        for key in ("direction", "include_globs", "exclude_globs", "enabled"):
            if key in updates:
                mapping[key] = updates[key]
        _validate_roots(mapping["source_root"], mapping["target_root"], True)
        mapping["updated_at"] = _now()
        _save_mappings(project_dir, mappings)
    return mapping


@router.delete("/{project_id}/mappings/{mapping_id}")
async def delete_sync_mapping(project_id: str, mapping_id: str):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        mappings = _load_mappings(project_dir)
        next_mappings = [item for item in mappings if item.get("id") != mapping_id]
        if len(next_mappings) == len(mappings):
            raise HTTPException(status_code=404, detail="Sync mapping not found")
        _save_mappings(project_dir, next_mappings)
    return {"status": "deleted", "mapping_id": mapping_id, "files_deleted": 0}


@router.post("/{project_id}/mappings/{mapping_id}/scan")
async def scan_sync_mapping(project_id: str, mapping_id: str):
    project_dir = _project_dir(project_id)
    mapping = _find_mapping(project_dir, mapping_id)
    if not mapping.get("enabled", True):
        raise HTTPException(status_code=409, detail="Sync mapping is disabled")
    scan = _scan_mapping(project_dir, mapping)
    path = _scan_path(project_dir, mapping_id, scan["scan_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scan, indent=2, ensure_ascii=False), encoding="utf-8")
    return scan


@router.get("/{project_id}/mappings/{mapping_id}/scans/{scan_id}")
async def get_sync_scan(project_id: str, mapping_id: str, scan_id: str):
    _project_dir(project_id)
    return _load_scan(_project_dir(project_id), mapping_id, scan_id)


@router.post("/{project_id}/mappings/{mapping_id}/apply")
async def apply_sync_mapping(project_id: str, mapping_id: str, body: SyncApplyRequest):
    project_dir = _project_dir(project_id)
    mapping = _find_mapping(project_dir, mapping_id)
    scan = _load_scan(project_dir, mapping_id, body.scan_id)
    records = {item.get("relative_path"): item for item in scan.get("records", []) if isinstance(item, dict)}
    requested = {item.relative_path: item.resolution for item in body.resolutions}
    if not requested:
        raise HTTPException(status_code=422, detail="Select at least one path resolution")
    source_root, target_root = _validate_roots(mapping["source_root"], mapping["target_root"], True)
    conflicts = []
    for relative, resolution in requested.items():
        _safe_id(relative.replace("/", "_"), "relative path")
        if Path(relative).is_absolute() or ".." in Path(relative).parts or relative not in records:
            conflicts.append({"relative_path": relative, "reason": "path_not_in_scan"})
            continue
        record = records[relative]
        source = _fingerprint(source_root / relative)
        target = _fingerprint(target_root / relative)
        if (source or {}).get("sha256") != (record.get("source") or {}).get("sha256") or (target or {}).get("sha256") != (record.get("target") or {}).get("sha256"):
            conflicts.append({"relative_path": relative, "reason": "changed_since_scan"})
            continue
        if resolution == "source_to_target" and not source:
            conflicts.append({"relative_path": relative, "reason": "source_missing"})
        elif resolution == "target_to_source" and not target:
            conflicts.append({"relative_path": relative, "reason": "target_missing"})
    if conflicts:
        raise HTTPException(status_code=409, detail={"message": "Sync scan is stale or incomplete", "conflicts": conflicts})

    applied = []
    skipped = []
    state = _load_state(project_dir, mapping_id)
    paths_state = state.setdefault("paths", {})
    async with _vault_write_lock():
        for relative, resolution in requested.items():
            if resolution == "skip":
                skipped.append(relative)
                continue
            source = source_root / relative
            target = target_root / relative
            source_path, target_path = (source, target) if resolution == "source_to_target" else (target, source)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = target_path.with_name(f".{target_path.name}.sync-{uuid.uuid4().hex[:8]}.tmp")
            shutil.copy2(source_path, temporary)
            temporary.replace(target_path)
            applied.append({"relative_path": relative, "resolution": resolution})
            source_after = _fingerprint(source_root / relative)
            target_after = _fingerprint(target_root / relative)
            paths_state[relative] = {
                "source_sha256": source_after.get("sha256") if source_after else None,
                "target_sha256": target_after.get("sha256") if target_after else None,
                "updated_at": _now(),
            }
        state["updated_at"] = _now()
        _save_state(project_dir, mapping_id, state)
    return {
        "mapping_id": mapping_id,
        "scan_id": body.scan_id,
        "applied": applied,
        "skipped": skipped,
        "files_deleted": 0,
        "delete_policy": "never",
    }
