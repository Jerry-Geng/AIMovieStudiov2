"""Credential-safe project backups with verified archive restore."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api.routes_shots import _vault_write_lock
from core import auth, project_history
from core.logic.job_ledger import list_jobs, upsert_job
from core.security import redact_sensitive


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
BACKUP_DIR = Path(__file__).resolve().parents[1] / ".state" / "project_backups"
LEDGER_DIR = Path(__file__).resolve().parents[1] / ".state" / "job_ledger"
BACKUP_SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_MEDIA_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff",
    ".mp4", ".mov", ".webm", ".mkv", ".avi", ".mp3", ".wav", ".flac", ".m4a", ".ogg",
}


class BackupCreateRequest(BaseModel):
    label: str = Field(default="", max_length=300)
    include_media: bool = True
    include_task_ledger: bool = True


class BackupRestoreRequest(BaseModel):
    target_project_id: str = Field(min_length=1, max_length=128)
    overwrite: bool = False
    restore_task_ledger: bool = True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise HTTPException(status_code=400, detail=f"Invalid {label}")
    return value


def _project_dir(project_id: str, *, require_exists: bool = True) -> Path:
    project_id = _safe_id(project_id, "project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or (require_exists and not project_dir.is_dir()):
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _backup_folder(project_id: str) -> Path:
    return BACKUP_DIR / _safe_id(project_id, "project id")


def _backup_path(project_id: str, backup_id: str) -> Path:
    backup_id = _safe_id(backup_id, "backup id")
    path = (_backup_folder(project_id) / f"{backup_id}.tar.gz").resolve()
    if path.parent != _backup_folder(project_id).resolve():
        raise HTTPException(status_code=400, detail="Invalid backup path")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Backup not found")
    return path


def _is_media(path: Path) -> bool:
    return path.suffix.lower() in _MEDIA_EXTENSIONS


def _iter_project_files(project_dir: Path, include_media: bool) -> list[tuple[Path, str]]:
    result: list[tuple[Path, str]] = []
    for directory, directories, filenames in os.walk(project_dir, followlinks=False):
        directory_path = Path(directory)
        directories[:] = [
            name for name in directories
            if name not in {".history", ".sync"} and not (directory_path / name).is_symlink()
        ]
        for filename in filenames:
            path = directory_path / filename
            if (
                path.is_symlink()
                or not path.is_file()
                or path.name == "audit.json"
                or (not include_media and _is_media(path))
            ):
                continue
            result.append((path, path.relative_to(project_dir).as_posix()))
    return sorted(result, key=lambda item: item[1])


def _digest_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _add_bytes(tar: tarfile.TarFile, name: str, payload: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(payload)
    info.mtime = int(datetime.now().timestamp())
    info.mode = 0o600
    tar.addfile(info, io.BytesIO(payload))


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        with tarfile.open(path, mode="r:gz") as archive:
            member = archive.getmember("manifest.json")
            if not member.isfile():
                raise ValueError("manifest is not a regular file")
            handle = archive.extractfile(member)
            payload = json.loads(handle.read().decode("utf-8")) if handle else None
    except (OSError, tarfile.TarError, KeyError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"Backup archive is invalid: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != BACKUP_SCHEMA_VERSION:
        raise HTTPException(status_code=422, detail="Backup manifest schema is invalid")
    return payload


def _summary(path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "backup_id": manifest.get("backup_id"),
        "project_id": manifest.get("source_project_id"),
        "label": manifest.get("label", ""),
        "created_at": manifest.get("created_at"),
        "archive_bytes": path.stat().st_size,
        "file_count": len(manifest.get("files", [])),
        "media_policy": manifest.get("media_policy"),
        "task_ledger_count": len(manifest.get("task_ledger", [])),
        "state_hash": manifest.get("project_state_hash"),
    }


def _create_archive(project_id: str, project_dir: Path, body: BackupCreateRequest, actor: dict[str, Any]) -> dict[str, Any]:
    backup_id = f"backup_{uuid.uuid4().hex[:16]}"
    destination_dir = _backup_folder(project_id)
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / f"{backup_id}.tar.gz"
    temporary: Optional[Path] = None
    files: list[dict[str, Any]] = []
    task_entries: list[dict[str, Any]] = []
    project_files = _iter_project_files(project_dir, body.include_media)
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=destination_dir, prefix=f".{backup_id}-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            with tarfile.open(fileobj=handle, mode="w:gz") as archive:
                for path, relative in project_files:
                    digest, size = _digest_file(path)
                    archive.add(path, arcname=f"project/{relative}", recursive=False)
                    files.append({"path": relative, "archive_path": f"project/{relative}", "sha256": digest, "bytes": size, "kind": "media" if _is_media(path) else "metadata"})
                if body.include_task_ledger:
                    for record in list_jobs(project_id=project_id, root=LEDGER_DIR):
                        job_type = str(record.get("job_type") or "unknown")
                        job_id = str(record.get("job_id") or "unknown")
                        encoded = json.dumps(record, ensure_ascii=False, indent=2, default=str).encode("utf-8")
                        archive_path = f"task_ledger/{job_type}/{hashlib.sha256(job_id.encode('utf-8')).hexdigest()}.json"
                        _add_bytes(archive, archive_path, encoded)
                        task_entries.append({"job_type": job_type, "job_id": job_id, "archive_path": archive_path, "sha256": hashlib.sha256(encoded).hexdigest(), "bytes": len(encoded)})
                manifest = {
                    "format": "ai-movie-studio-project-backup",
                    "schema_version": BACKUP_SCHEMA_VERSION,
                    "backup_id": backup_id,
                    "source_project_id": project_id,
                    "label": body.label.strip(),
                    "created_at": _now(),
                    "actor": {"id": str(actor.get("id", "local")), "username": str(actor.get("username", "Local User"))},
                    "project_state_hash": project_history.metadata_manifest(project_dir)["state_hash"],
                    "media_policy": "included_as_bytes" if body.include_media else "metadata_only",
                    "task_ledger_policy": "included" if body.include_task_ledger else "excluded",
                    "files": files,
                    "task_ledger": task_entries,
                    "credential_policy": "persisted_project_state_only",
                    "restore_policy": "never_extract_symlinks_or_absolute_paths",
                }
                manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
                _add_bytes(archive, "manifest.json", manifest_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    except (OSError, tarfile.TarError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not create project backup: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return _summary(destination, manifest)


def _safe_member_name(name: str) -> str:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or "\x00" in name:
        raise HTTPException(status_code=422, detail=f"Backup contains an unsafe path: {name}")
    return path.as_posix()


def _restore_member(archive: tarfile.TarFile, member: tarfile.TarInfo, destination: Path, expected: dict[str, Any]) -> None:
    if not member.isfile() or member.issym() or member.islnk():
        raise HTTPException(status_code=422, detail=f"Backup member is not a regular file: {member.name}")
    source = archive.extractfile(member)
    if source is None:
        raise HTTPException(status_code=422, detail=f"Backup member cannot be read: {member.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written_size = 0
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=destination.parent, prefix=f".{destination.name}-", suffix=".restore", delete=False) as handle:
            temporary = Path(handle.name)
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                handle.write(chunk)
                written_size += len(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if written_size != expected.get("bytes") or digest.hexdigest() != expected.get("sha256"):
            raise HTTPException(status_code=422, detail=f"Backup hash mismatch: {member.name}")
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _restore_archive(source_project_id: str, backup_path: Path, request: BackupRestoreRequest, actor: dict[str, Any]) -> dict[str, Any]:
    manifest = _read_manifest(backup_path)
    if manifest.get("source_project_id") != source_project_id:
        raise HTTPException(status_code=422, detail="Backup source project does not match the request")
    target_id = _safe_id(request.target_project_id, "target project id")
    target_dir = _project_dir(target_id, require_exists=False)
    if target_dir.exists() and any(target_dir.iterdir()) and not request.overwrite:
        raise HTTPException(status_code=409, detail="Target project directory is not empty; set overwrite=true explicitly")
    target_dir.mkdir(parents=True, exist_ok=True)
    expected_files = {item["archive_path"]: item for item in manifest.get("files", []) if isinstance(item, dict) and isinstance(item.get("archive_path"), str)}
    expected_tasks = {item["archive_path"]: item for item in manifest.get("task_ledger", []) if isinstance(item, dict) and isinstance(item.get("archive_path"), str)}
    restored_files: list[str] = []
    restored_jobs: list[dict[str, str]] = []
    with tarfile.open(backup_path, mode="r:gz") as archive:
        members = {member.name: member for member in archive.getmembers()}
        for member in members.values():
            _safe_member_name(member.name)
            if member.issym() or member.islnk():
                raise HTTPException(status_code=422, detail=f"Backup contains a link member: {member.name}")
        if "manifest.json" not in members:
            raise HTTPException(status_code=422, detail="Backup manifest is missing")
        for archive_path, entry in expected_files.items():
            safe_name = _safe_member_name(archive_path)
            if not safe_name.startswith("project/"):
                raise HTTPException(status_code=422, detail=f"Backup project path is invalid: {safe_name}")
            member = members.get(safe_name)
            if member is None:
                raise HTTPException(status_code=422, detail=f"Backup file is missing: {safe_name}")
            relative = safe_name.removeprefix("project/")
            _restore_member(archive, member, target_dir / relative, entry)
            restored_files.append(relative)
        if request.restore_task_ledger:
            for archive_path, entry in expected_tasks.items():
                safe_name = _safe_member_name(archive_path)
                member = members.get(safe_name)
                if member is None:
                    raise HTTPException(status_code=422, detail=f"Task ledger file is missing: {safe_name}")
                if not member.isfile():
                    raise HTTPException(status_code=422, detail=f"Task ledger member is not a regular file: {safe_name}")
                source = archive.extractfile(member)
                if source is None:
                    raise HTTPException(status_code=422, detail=f"Task ledger file cannot be read: {safe_name}")
                raw = source.read()
                if len(raw) != entry.get("bytes") or hashlib.sha256(raw).hexdigest() != entry.get("sha256"):
                    raise HTTPException(status_code=422, detail=f"Task ledger hash mismatch: {safe_name}")
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise HTTPException(status_code=422, detail=f"Task ledger JSON is invalid: {safe_name}") from exc
                if not isinstance(record, dict):
                    raise HTTPException(status_code=422, detail=f"Task ledger record is invalid: {safe_name}")
                original_job_id = str(record.get("job_id") or entry.get("job_id") or "restored")
                suffix = hashlib.sha256(f"{manifest['backup_id']}:{original_job_id}".encode("utf-8")).hexdigest()[:12]
                restored_job_id = f"restore_{suffix}_{re.sub(r'[^A-Za-z0-9_-]', '_', original_job_id)[:72]}"
                metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
                metadata = {**metadata, "restored_from_backup": manifest["backup_id"], "restored_original_job_id": original_job_id}
                upsert_job(
                    str(record.get("job_type") or entry.get("job_type") or "restored"),
                    restored_job_id,
                    project_id=target_id,
                    status=str(record.get("status") or "restored"),
                    request_snapshot=record.get("request_snapshot"),
                    state=record.get("state"),
                    result_snapshot=record.get("result_snapshot"),
                    error=record.get("error"),
                    metadata=redact_sensitive(metadata),
                    root=LEDGER_DIR,
                )
                restored_jobs.append({"original_job_id": original_job_id, "job_id": restored_job_id})
    project_history.record_audit_event(
        target_dir,
        action="backup.restore",
        method="POST",
        path=f"/api/project-backups/{source_project_id}/{manifest['backup_id']}/restore",
        resource_type="project_backup",
        resource_id=manifest["backup_id"],
        actor=actor,
        metadata={"restored_files": len(restored_files), "restored_jobs": len(restored_jobs), "source_project_id": source_project_id},
    )
    return {
        "backup_id": manifest["backup_id"],
        "source_project_id": source_project_id,
        "target_project_id": target_id,
        "restored_files": sorted(restored_files),
        "restored_jobs": restored_jobs,
        "media_policy": manifest.get("media_policy"),
        "preserved_existing_files": bool(request.overwrite),
    }


def _request_actor(request: Request) -> dict[str, str]:
    actor = getattr(request.state, "auth_user", None)
    return {"id": str(actor.get("id", "local")), "username": str(actor.get("username", "Local User"))} if isinstance(actor, dict) else {"id": "local", "username": "Local User"}


@router.get("/{project_id}")
async def list_project_backups(project_id: str):
    _project_dir(project_id)
    folder = _backup_folder(project_id)
    if not folder.exists():
        return {"project_id": project_id, "backups": []}
    result = []
    for path in sorted(folder.glob("backup_*.tar.gz"), reverse=True):
        try:
            result.append(_summary(path, _read_manifest(path)))
        except HTTPException:
            continue
    return {"project_id": project_id, "backups": result}


@router.post("/{project_id}", status_code=201)
async def create_project_backup(project_id: str, body: BackupCreateRequest, request: Request):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        summary = _create_archive(project_id, project_dir, body, _request_actor(request))
        project_history.record_audit_event(
            project_dir,
            action="backup.create",
            method="POST",
            path=f"/api/project-backups/{project_id}",
            resource_type="project_backup",
            resource_id=summary["backup_id"],
            actor=_request_actor(request),
            metadata={"include_media": body.include_media, "include_task_ledger": body.include_task_ledger, "file_count": summary["file_count"]},
        )
    return summary


@router.get("/{project_id}/{backup_id}")
async def get_project_backup(project_id: str, backup_id: str):
    path = _backup_path(project_id, backup_id)
    return {"manifest": _read_manifest(path), "summary": _summary(path, _read_manifest(path))}


@router.get("/{project_id}/{backup_id}/download")
async def download_project_backup(project_id: str, backup_id: str):
    path = _backup_path(project_id, backup_id)
    return FileResponse(path, media_type="application/gzip", filename=path.name)


@router.post("/{project_id}/{backup_id}/restore")
async def restore_project_backup(project_id: str, backup_id: str, body: BackupRestoreRequest, request: Request):
    path = _backup_path(project_id, backup_id)
    target_id = _safe_id(body.target_project_id, "target project id")
    target_dir = _project_dir(target_id, require_exists=False)
    actor = getattr(request.state, "auth_user", None)
    if target_dir.exists() and target_id != project_id and auth.auth_enabled() and not auth.can_access_project(target_id, actor, "edit"):
        raise HTTPException(status_code=403, detail="Permission denied for target project")
    async with _vault_write_lock():
        return _restore_archive(project_id, path, body, _request_actor(request))
