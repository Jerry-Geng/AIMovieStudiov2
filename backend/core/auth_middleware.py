"""Opt-in request authentication and project permission enforcement."""

from __future__ import annotations

import json
from typing import Optional
from urllib.parse import unquote

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from core import auth
from core.request_context import reset_actor, set_actor


_SCOPED_RESOURCES = {
    "projects", "assets", "scenes", "view-variants", "timeline", "subtitles",
    "timeline-suggestions", "export", "previs", "canvas", "storyboards",
    "shot-groups", "shot-rows", "reference-packages", "continuity-checks",
    "world-cards", "design-sheets", "shot-continuity", "video-reviews",
    "video-edits", "frame-cleanup", "delivery-presets", "director-templates",
    "comments", "project-history", "sync", "usage", "project-sync", "project-backups", "tasks", "discovery", "source-text", "creation",
}

_GENERATION_PREFIXES = (
    "/api/generate", "/api/queues", "/api/audio", "/api/shots/frame",
    "/api/shots/video", "/api/shots/retake", "/api/shots/targeted-edit",
    "/api/shots/variation", "/api/shots/angles", "/api/shots/long-take",
)


def _token_from_request(request: Request) -> Optional[str]:
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    cookie = request.cookies.get("aims2_auth_token")
    return cookie.strip() if cookie else None


def _is_public(path: str) -> bool:
    return path in {"/", "/health", "/docs", "/redoc", "/openapi.json"} or path.startswith("/api/auth/")


def _project_id_from_path(request: Request) -> Optional[str]:
    path = request.url.path
    parts = [unquote(part) for part in path.strip("/").split("/") if part]
    if not parts:
        return None
    if parts[0] == "assets" and len(parts) >= 2:
        return parts[1]
    if len(parts) < 3 or parts[0] != "api":
        return None
    resource = parts[1]
    if resource in _SCOPED_RESOURCES:
        return parts[2]
    if resource == "queues":
        if len(parts) >= 4 and parts[2] == "projects":
            return parts[3]
        if len(parts) >= 3 and parts[2] not in {"projects", "recoverable"}:
            return parts[2]
    return None


async def _project_id_from_request(request: Request) -> Optional[str]:
    path = request.url.path
    query_project = request.query_params.get("project_id") or request.query_params.get("projectId")
    if query_project:
        return query_project
    path_project = _project_id_from_path(request)
    if path_project:
        return path_project
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return None
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" not in content_type:
        return None
    try:
        body = await request.body()
        request._body = body  # Starlette's Request.json() reuses this cache.
        payload = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict):
        project_id = payload.get("project_id") or payload.get("projectId")
        if project_id:
            return str(project_id)
        shot_id = payload.get("shot_id") or payload.get("shotId")
        if shot_id:
            return auth.find_project_for_shot(str(shot_id))
    return None


def _permission(request: Request) -> str:
    path = request.url.path
    method = request.method.upper()
    if "/members" in path:
        return "members"
    if path.startswith("/api/comments") and method not in {"GET", "HEAD"}:
        return "comment"
    if path.startswith("/api/sync") and path.endswith("/scan"):
        return "read"
    if path.startswith("/api/project-sync"):
        return "read"
    if path.startswith("/api/settings") or path.startswith("/api/driver-config"):
        return "admin"
    if path.startswith("/api/model-catalog") and method not in {"GET", "HEAD"}:
        return "admin"
    if method in {"GET", "HEAD"}:
        return "read"
    if "/render" in path or path.startswith("/api/export"):
        return "export"
    if path.startswith(_GENERATION_PREFIXES):
        return "generate"
    return "edit"


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not auth.auth_enabled() or request.method.upper() == "OPTIONS" or _is_public(request.url.path):
            return await call_next(request)

        user = auth.user_from_token(_token_from_request(request))
        if not user:
            return JSONResponse(
                {"detail": "Authentication required", "code": "auth_required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.auth_user = user

        permission = _permission(request)
        project_id = await _project_id_from_request(request)
        if project_id:
            allowed = auth.can_access_project(project_id, user, permission)
        elif permission == "admin":
            allowed = auth.is_site_admin(user)
        else:
            # Global discovery and project creation are available to any
            # authenticated user; project-scoped writes are checked above.
            allowed = True

        if not allowed:
            return JSONResponse(
                {
                    "detail": f"Permission denied: {permission}",
                    "code": "permission_denied",
                    "permission": permission,
                    "project_id": project_id,
                },
                status_code=403,
            )
        actor_token = set_actor(user)
        try:
            return await call_next(request)
        finally:
            reset_actor(actor_token)
