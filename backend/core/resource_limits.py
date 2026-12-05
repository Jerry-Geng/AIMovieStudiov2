"""Process-wide request and storage safety limits.

The workstation is intentionally local-first, but a browser or an external
agent can still submit more work than the V100, disk, or backend process can
handle.  This module keeps the limits dependency-free and configurable through
environment variables so the same code works on a desktop, a NAS-backed host,
or a test process.

The guard checks request headers before FastAPI consumes a body.  It therefore
does not buffer uploads in memory and does not inspect media contents.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


DEFAULT_MAX_CONCURRENT_REQUESTS = 32
DEFAULT_MAX_REQUEST_BYTES = 4 * 1024**3
DEFAULT_MIN_FREE_BYTES = 2 * 1024**3
DEFAULT_MAX_QUEUE_SCENES = 500
DEFAULT_MAX_QUEUE_SHOTS = 5000

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH"})
_SIZE_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?i?b)?\s*$", re.IGNORECASE)


def parse_size(value: Any, default: int) -> int:
    """Parse bytes with optional B/KiB/MiB/GiB/TiB suffixes.

    ``0``, ``off`` and ``disabled`` intentionally disable a limit.  Invalid
    values fall back to the supplied default so a typo never makes a service
    unbounded by accident.
    """

    if value is None:
        return default
    raw = str(value).strip()
    if not raw:
        return default
    if raw.lower() in {"0", "off", "none", "disabled"}:
        return 0
    match = _SIZE_PATTERN.fullmatch(raw)
    if not match:
        return default
    number = float(match.group(1))
    suffix = (match.group(2) or "b").lower()
    multiplier = {
        "b": 1,
        "kb": 1000,
        "kib": 1024,
        "mb": 1000**2,
        "mib": 1024**2,
        "gb": 1000**3,
        "gib": 1024**3,
        "tb": 1000**4,
        "tib": 1024**4,
    }.get(suffix)
    if multiplier is None:
        return default
    return max(0, int(number * multiplier))


def _env_size(name: str, default: int) -> int:
    return parse_size(os.getenv(name), default)


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


@dataclass(frozen=True)
class ResourceLimits:
    """Effective resource policy for the current process."""

    max_concurrent_requests: int = DEFAULT_MAX_CONCURRENT_REQUESTS
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES
    max_queue_scenes: int = DEFAULT_MAX_QUEUE_SCENES
    max_queue_shots: int = DEFAULT_MAX_QUEUE_SHOTS

    @classmethod
    def from_env(cls) -> "ResourceLimits":
        return cls(
            max_concurrent_requests=_env_int(
                "AI_MOVIE_STUDIO_MAX_CONCURRENT_REQUESTS",
                DEFAULT_MAX_CONCURRENT_REQUESTS,
            ),
            max_request_bytes=_env_size(
                "AI_MOVIE_STUDIO_MAX_REQUEST_BYTES",
                DEFAULT_MAX_REQUEST_BYTES,
            ),
            min_free_bytes=_env_size(
                "AI_MOVIE_STUDIO_MIN_FREE_BYTES",
                DEFAULT_MIN_FREE_BYTES,
            ),
            max_queue_scenes=_env_int(
                "AI_MOVIE_STUDIO_MAX_QUEUE_SCENES",
                DEFAULT_MAX_QUEUE_SCENES,
            ),
            max_queue_shots=_env_int(
                "AI_MOVIE_STUDIO_MAX_QUEUE_SHOTS",
                DEFAULT_MAX_QUEUE_SHOTS,
            ),
        )

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def default_storage_root() -> Path:
    return Path(__file__).resolve().parent.parent / "assets"


def disk_snapshot(root: Path | str | None = None) -> dict[str, Any]:
    target = Path(root) if root is not None else default_storage_root()
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        return {
            "path": str(target),
            "available": False,
            "error": f"{type(exc).__name__}: {exc}",
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
        }
    return {
        "path": str(target),
        "available": True,
        "error": None,
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
    }


def write_violation(
    *,
    limits: ResourceLimits | None = None,
    root: Path | str | None = None,
    incoming_bytes: int = 0,
) -> dict[str, Any] | None:
    """Return a structured write rejection, or ``None`` when safe to write."""

    limits = limits or ResourceLimits.from_env()
    if incoming_bytes < 0:
        return {
            "code": "invalid_content_length",
            "message": "Content-Length cannot be negative",
        }
    if limits.max_request_bytes and incoming_bytes > limits.max_request_bytes:
        return {
            "code": "request_too_large",
            "message": "Request body exceeds the configured resource limit",
            "incoming_bytes": incoming_bytes,
            "max_request_bytes": limits.max_request_bytes,
        }
    if limits.min_free_bytes == 0:
        return None

    storage = disk_snapshot(root)
    if not storage["available"]:
        return {
            "code": "storage_unavailable",
            "message": "Storage capacity could not be checked; write was refused",
            "storage": storage,
        }
    if storage["free_bytes"] - incoming_bytes < limits.min_free_bytes:
        return {
            "code": "storage_pressure",
            "message": "Insufficient free storage for a safe write",
            "free_bytes": storage["free_bytes"],
            "incoming_bytes": incoming_bytes,
            "min_free_bytes": limits.min_free_bytes,
        }
    return None


class RequestBudget:
    """Thread-safe counter used by the ASGI middleware and tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = 0

    def try_acquire(self, limit: int) -> bool:
        with self._lock:
            if self._active >= limit:
                return False
            self._active += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)

    @property
    def active(self) -> int:
        with self._lock:
            return self._active


REQUEST_BUDGET = RequestBudget()


def _content_length(request: Request) -> Optional[int]:
    value = request.headers.get("content-length")
    if value is None:
        return 0
    try:
        parsed = int(value)
    except ValueError:
        return -1
    return parsed


class ResourceGuardMiddleware(BaseHTTPMiddleware):
    """Reject overload and unsafe writes before route handlers start."""

    def __init__(self, app, storage_root: Path | str | None = None):
        super().__init__(app)
        self.storage_root = Path(storage_root) if storage_root is not None else None

    @staticmethod
    def _response(status_code: int, code: str, message: str, **extra: Any) -> JSONResponse:
        return JSONResponse(
            {"detail": {"code": code, "message": message, **extra}},
            status_code=status_code,
            headers={"Retry-After": "1"} if status_code == 503 else {},
        )

    async def dispatch(self, request: Request, call_next):
        limits = ResourceLimits.from_env()
        if not REQUEST_BUDGET.try_acquire(limits.max_concurrent_requests):
            return self._response(
                503,
                "request_concurrency_limit",
                "Too many requests are being processed; retry shortly",
                active_requests=REQUEST_BUDGET.active,
                max_concurrent_requests=limits.max_concurrent_requests,
            )
        try:
            if request.method.upper() in _MUTATING_METHODS:
                incoming_bytes = _content_length(request)
                violation = write_violation(
                    limits=limits,
                    root=self.storage_root,
                    incoming_bytes=incoming_bytes,
                )
                if violation:
                    code = violation.get("code", "resource_limit")
                    status_code = 413 if code == "request_too_large" else 400 if code == "invalid_content_length" else 507
                    detail = dict(violation)
                    detail.pop("code", None)
                    message = detail.pop("message", "Resource limit rejected the request")
                    return self._response(status_code, code, message, **detail)
            return await call_next(request)
        finally:
            REQUEST_BUDGET.release()


def build_resource_status(root: Path | str | None = None) -> dict[str, Any]:
    limits = ResourceLimits.from_env()
    storage = disk_snapshot(root)
    healthy = bool(storage["available"])
    if limits.min_free_bytes and storage["free_bytes"] is not None:
        healthy = healthy and storage["free_bytes"] >= limits.min_free_bytes
    return {
        "status": "ok" if healthy else "degraded",
        "active_requests": REQUEST_BUDGET.active,
        "limits": limits.as_dict(),
        "storage": storage,
    }
