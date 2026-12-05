"""Atomic, project-scoped ledger for long-running generation jobs."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable

from core.security import redact_sensitive
from core.request_context import get_actor


LEDGER_SCHEMA_VERSION = 1
LEDGER_DIR = Path(__file__).resolve().parents[2] / ".state" / "job_ledger"
_write_lock = threading.RLock()


def _validate_part(value: str, label: str) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 128
        or value in {".", ".."}
        or any(char in value for char in ("/", "\\", chr(0)))
    ):
        raise ValueError(f"Invalid {label}")


def _job_path(root: Path, job_type: str, job_id: str) -> Path:
    _validate_part(job_type, "job type")
    _validate_part(job_id, "job id")
    job_key = sha256(job_id.encode("utf-8")).hexdigest()
    return root / job_type / f"{job_key}.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def read_job(job_type: str, job_id: str, root: Path = LEDGER_DIR) -> dict[str, Any] | None:
    path = _job_path(root, job_type, job_id)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError):
        return None
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != LEDGER_SCHEMA_VERSION
        or record.get("job_type") != job_type
        or record.get("job_id") != job_id
    ):
        return None
    return record


def upsert_job(
    job_type: str,
    job_id: str,
    *,
    project_id: str | None,
    status: str,
    request_snapshot: Any = None,
    state: Any = None,
    result_snapshot: Any = None,
    error: str | None = None,
    clear_error: bool = False,
    metadata: dict[str, Any] | None = None,
    root: Path = LEDGER_DIR,
) -> dict[str, Any]:
    _validate_part(job_type, "job type")
    _validate_part(job_id, "job id")
    if project_id is not None:
        _validate_part(project_id, "project id")
    if not isinstance(status, str) or not status or len(status) > 64:
        raise ValueError("Invalid job status")
    if error is not None and (not isinstance(error, str) or len(error) > 10_000):
        raise ValueError("Invalid job error")

    with _write_lock:
        previous = read_job(job_type, job_id, root) or {}
        actor = get_actor() or previous.get("actor") or {"id": "local", "username": "Local User"}
        record = {
            "schema_version": LEDGER_SCHEMA_VERSION,
            "job_type": job_type,
            "job_id": job_id,
            "project_id": project_id if project_id is not None else previous.get("project_id"),
            "status": status,
            "created_at": previous.get("created_at") or _now(),
            "updated_at": _now(),
            "actor": actor,
            "request_snapshot": redact_sensitive(
                request_snapshot if request_snapshot is not None
                else previous.get("request_snapshot")
            ),
            "state": redact_sensitive(state if state is not None else previous.get("state")),
            "result_snapshot": redact_sensitive(
                result_snapshot if result_snapshot is not None
                else previous.get("result_snapshot")
            ),
            "error": None if clear_error else redact_sensitive(error if error is not None else previous.get("error")),
            "metadata": redact_sensitive(metadata if metadata is not None else previous.get("metadata", {})),
        }
        path = _job_path(root, job_type, job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.stem}-",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(record, temporary, ensure_ascii=False, indent=2, default=str)
                temporary.write("\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return record


def list_jobs(
    *,
    project_id: str | None = None,
    job_types: Iterable[str] | None = None,
    root: Path = LEDGER_DIR,
) -> list[dict[str, Any]]:
    if project_id is not None:
        _validate_part(project_id, "project id")
    if job_types is not None:
        types = list(job_types)
    elif root.exists():
        types = [path.name for path in root.iterdir() if path.is_dir()]
    else:
        types = []
    records = []
    for job_type in types:
        _validate_part(job_type, "job type")
        folder = root / job_type
        if not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (
                not isinstance(record, dict)
                or record.get("schema_version") != LEDGER_SCHEMA_VERSION
                or record.get("job_type") != job_type
            ):
                continue
            if project_id is None or record.get("project_id") == project_id:
                records.append(record)
    return sorted(records, key=lambda item: item.get("updated_at", ""), reverse=True)
