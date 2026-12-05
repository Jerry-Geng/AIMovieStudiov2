"""Best-effort audit capture for project-scoped mutating API requests."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from core import project_history


VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"


_SCOPED_RESOURCES = {
    "projects", "assets", "scenes", "view-variants", "timeline", "subtitles",
    "timeline-suggestions", "export", "previs", "canvas", "storyboards",
    "shot-groups", "shot-rows", "reference-packages", "continuity-checks",
    "world-cards", "design-sheets", "shot-continuity", "video-reviews",
    "video-edits", "frame-cleanup", "delivery-presets", "director-templates",
    "comments", "project-history", "sync", "usage", "project-sync", "project-backups",
}


def _project_id(request: Request) -> tuple[str | None, str | None]:
    parts = [unquote(item) for item in request.url.path.strip("/").split("/") if item]
    if parts and parts[0] == "assets" and len(parts) >= 2:
        return parts[1], "assets"
    if len(parts) >= 3 and parts[0] == "api":
        resource = parts[1]
        if resource in _SCOPED_RESOURCES:
            return parts[2], resource
        if resource == "queues":
            if len(parts) >= 4 and parts[2] == "projects":
                return parts[3], resource
            if len(parts) >= 3 and parts[2] not in {"projects", "recoverable"}:
                return parts[2], resource
    query_project = request.query_params.get("project_id") or request.query_params.get("projectId")
    return query_project, parts[1] if len(parts) >= 2 and parts[0] == "api" else None


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        method = request.method.upper()
        path = request.url.path
        if method in {"POST", "PUT", "PATCH", "DELETE"} and path.startswith("/api") and not path.startswith("/api/project-history"):
            project_id, resource = _project_id(request)
            if project_id and project_id not in {".", ".."} and "/" not in project_id and "\\" not in project_id:
                actor = getattr(request.state, "auth_user", None)
                try:
                    project_dir = (VAULT_DIR / project_id).resolve()
                    if project_dir.parent != VAULT_DIR.resolve():
                        return response
                    project_history.record_audit_event(
                        project_dir,
                        action=f"api.{resource or 'project'}.{method.lower()}",
                        method=method,
                        path=path,
                        resource_type=resource,
                        resource_id=project_id,
                        status_code=response.status_code,
                        actor=actor,
                    )
                except Exception:
                    # Audit logging must not turn a successful production
                    # operation into a 500 response.
                    pass
        return response
