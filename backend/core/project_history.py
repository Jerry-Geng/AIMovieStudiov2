"""Metadata-only project snapshots, comparisons, audit events and cost views.

Snapshots intentionally contain JSON project state and media references, not
image/video/audio bytes.  This keeps versioning cheap and avoids silently
copying private generated media while still making the production graph,
timeline and generation recipes recoverable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional


SNAPSHOT_SCHEMA_VERSION = 1
AUDIT_SCHEMA_VERSION = 1
MAX_METADATA_FILE_BYTES = 64 * 1024 * 1024
MAX_AUDIT_EVENTS = 5_000
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class ProjectHistoryError(ValueError):
    """A safe project-history validation or conflict error."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_id(value: str, label: str) -> None:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ProjectHistoryError(f"Invalid {label}")


def _snapshot_root(project_dir: Path) -> Path:
    return project_dir / ".history" / "snapshots"


def _audit_path(project_dir: Path) -> Path:
    return project_dir / "audit.json"


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _metadata_files(project_dir: Path) -> list[Path]:
    files: list[Path] = []
    if not project_dir.exists():
        return files
    for path in project_dir.rglob("*.json"):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(project_dir)
        if ".history" in relative.parts or ".sync" in relative.parts or relative.name == "audit.json":
            continue
        if path.stat().st_size > MAX_METADATA_FILE_BYTES:
            raise ProjectHistoryError(f"Metadata file is too large: {relative}")
        files.append(path)
    return sorted(files, key=lambda item: item.relative_to(project_dir).as_posix())


def metadata_manifest(project_dir: Path) -> dict[str, Any]:
    files = []
    for path in _metadata_files(project_dir):
        relative = path.relative_to(project_dir).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        files.append({"path": relative, "sha256": digest, "bytes": path.stat().st_size})
    state_hash = hashlib.sha256(
        "\n".join(f"{item['path']}:{item['sha256']}" for item in files).encode("utf-8")
    ).hexdigest()
    return {"state_hash": state_hash, "files": files}


def _actor(actor: Optional[dict[str, Any]]) -> dict[str, str]:
    if not actor:
        return {"id": "local", "username": "Local User"}
    return {"id": str(actor.get("id", "local")), "username": str(actor.get("username", "Local User"))}


def create_snapshot(
    project_dir: Path,
    *,
    label: str = "",
    note: str = "",
    actor: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if not project_dir.is_dir():
        raise ProjectHistoryError("Project not found")
    manifest = metadata_manifest(project_dir)
    snapshot_id = f"snapshot_{uuid.uuid4().hex[:12]}"
    root = _snapshot_root(project_dir)
    temporary_root = root / f".tmp-{snapshot_id}"
    final_root = root / snapshot_id
    temporary_root.mkdir(parents=True, exist_ok=False)
    try:
        files_root = temporary_root / "files"
        for item in manifest["files"]:
            source = project_dir / item["path"]
            target = files_root / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        snapshot = {
            "schema_version": SNAPSHOT_SCHEMA_VERSION,
            "id": snapshot_id,
            "label": str(label or "")[:300],
            "note": str(note or "")[:10_000],
            "created_at": utc_now(),
            "actor": _actor(actor),
            "state_hash": manifest["state_hash"],
            "files": manifest["files"],
            "media_policy": "metadata_only",
        }
        _atomic_write_json(temporary_root / "manifest.json", snapshot)
        temporary_root.replace(final_root)
        return snapshot
    except Exception:
        shutil.rmtree(temporary_root, ignore_errors=True)
        raise


def _load_snapshot(project_dir: Path, snapshot_id: str) -> tuple[Path, dict[str, Any]]:
    _safe_id(snapshot_id, "snapshot id")
    root = _snapshot_root(project_dir) / snapshot_id
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ProjectHistoryError("Snapshot not found")
    try:
        snapshot = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectHistoryError("Snapshot manifest is unreadable") from exc
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise ProjectHistoryError("Snapshot manifest is invalid")
    return root, snapshot


def list_snapshots(project_dir: Path) -> list[dict[str, Any]]:
    root = _snapshot_root(project_dir)
    if not root.is_dir():
        return []
    result = []
    for entry in root.iterdir():
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            _, snapshot = _load_snapshot(project_dir, entry.name)
        except ProjectHistoryError:
            continue
        result.append(snapshot)
    return sorted(result, key=lambda item: item.get("created_at", ""), reverse=True)


def compare_snapshot(project_dir: Path, snapshot_id: str) -> dict[str, Any]:
    _, snapshot = _load_snapshot(project_dir, snapshot_id)
    current = metadata_manifest(project_dir)
    expected = {item["path"]: item for item in snapshot.get("files", [])}
    actual = {item["path"]: item for item in current["files"]}
    added = sorted(path for path in actual.keys() - expected.keys())
    removed = sorted(path for path in expected.keys() - actual.keys())
    changed = sorted(
        path for path in actual.keys() & expected.keys()
        if actual[path].get("sha256") != expected[path].get("sha256")
    )
    return {
        "snapshot_id": snapshot_id,
        "snapshot_state_hash": snapshot.get("state_hash"),
        "current_state_hash": current["state_hash"],
        "matches": not added and not removed and not changed,
        "added": added,
        "removed": removed,
        "changed": changed,
        "media_policy": "metadata_only",
    }


def restore_snapshot(
    project_dir: Path,
    snapshot_id: str,
    *,
    expected_state_hash: Optional[str] = None,
    actor: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    snapshot_root, snapshot = _load_snapshot(project_dir, snapshot_id)
    current = metadata_manifest(project_dir)
    if expected_state_hash and expected_state_hash != current["state_hash"]:
        raise ProjectHistoryError("Project changed since the restore preview")
    safety = create_snapshot(
        project_dir,
        label=f"Before restore {snapshot_id}",
        note="Automatic safety snapshot created before restore",
        actor=actor,
    )
    restored: list[str] = []
    for item in snapshot.get("files", []):
        relative = item.get("path")
        if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ProjectHistoryError("Snapshot contains an invalid file path")
        source = snapshot_root / "files" / relative
        target = project_dir / relative
        if not source.is_file():
            raise ProjectHistoryError(f"Snapshot file is missing: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.restore-{uuid.uuid4().hex[:8]}.tmp")
        shutil.copyfile(source, temporary)
        temporary.replace(target)
        restored.append(relative)
    return {
        "snapshot": snapshot,
        "safety_snapshot": safety,
        "restored_files": sorted(restored),
        "preserved_extra_files": sorted(set(item["path"] for item in current["files"]) - set(restored)),
        "media_policy": "metadata_only",
    }


def record_audit_event(
    project_dir: Path,
    *,
    action: str,
    method: str = "",
    path: str = "",
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    status_code: Optional[int] = None,
    actor: Optional[dict[str, Any]] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if not project_dir.is_dir():
        raise ProjectHistoryError("Project not found")
    try:
        payload = json.loads(_audit_path(project_dir).read_text(encoding="utf-8")) if _audit_path(project_dir).exists() else {}
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectHistoryError("Audit log is unreadable") from exc
    events = payload.get("events", []) if isinstance(payload, dict) else []
    if not isinstance(events, list):
        events = []
    event = {
        "id": f"audit_{uuid.uuid4().hex[:12]}",
        "created_at": utc_now(),
        "action": str(action)[:128],
        "method": str(method)[:16],
        "path": str(path)[:512],
        "resource_type": str(resource_type)[:128] if resource_type else None,
        "resource_id": str(resource_id)[:256] if resource_id else None,
        "status_code": status_code,
        "actor": _actor(actor),
        "metadata": metadata if isinstance(metadata, dict) else {},
    }
    events.append(event)
    events = events[-MAX_AUDIT_EVENTS:]
    _atomic_write_json(_audit_path(project_dir), {"schema_version": AUDIT_SCHEMA_VERSION, "events": events})
    return event


def list_audit_events(project_dir: Path, *, limit: int = 100, action: Optional[str] = None) -> list[dict[str, Any]]:
    if not project_dir.is_dir():
        raise ProjectHistoryError("Project not found")
    path = _audit_path(project_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectHistoryError("Audit log is unreadable") from exc
    events = payload.get("events", []) if isinstance(payload, dict) else []
    if action:
        events = [item for item in events if item.get("action") == action]
    return list(reversed(events[-max(1, min(limit, 500)):]))
