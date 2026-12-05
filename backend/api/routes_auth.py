"""Authentication, users, and project membership endpoints."""

from __future__ import annotations

import os
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core import auth


router = APIRouter()


class BootstrapRequest(BaseModel):
    username: str
    password: str
    email: str = ""


class LoginRequest(BaseModel):
    identifier: str
    password: str


class MemberCreateRequest(BaseModel):
    username: str
    role: str = "viewer"


class MemberRoleRequest(BaseModel):
    role: str


def _request_token(request: Request) -> Optional[str]:
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    cookie = request.cookies.get("aims2_auth_token")
    return cookie.strip() if cookie else None


def _current_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "auth_user", None)
    if user:
        return user
    user = auth.user_from_token(_request_token(request))
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    request.state.auth_user = user
    return user


def _session_response(token: str, user: dict[str, Any], expires_at: str) -> JSONResponse:
    response = JSONResponse({"token": token, "expires_at": expires_at, "user": user})
    secure = os.getenv("AI_MOVIE_STUDIO_AUTH_SECURE_COOKIE", "").strip().lower() in {"1", "true", "yes", "on"}
    response.set_cookie(
        "aims2_auth_token", token, max_age=auth.token_ttl_seconds(), httponly=True,
        secure=secure, samesite="lax", path="/",
    )
    return response


def _error_status(exc: auth.AuthStoreError) -> int:
    message = str(exc)
    if "already" in message.lower() or "exists" in message.lower():
        return 409
    if "not found" in message.lower():
        return 404
    return 422


@router.get("/auth/status")
async def auth_status():
    return {
        "enabled": auth.auth_enabled(),
        "bootstrap_required": auth.bootstrap_required(),
        "token_ttl_seconds": auth.token_ttl_seconds(),
    }


@router.post("/auth/bootstrap")
async def bootstrap(body: BootstrapRequest):
    if not auth.auth_enabled():
        raise HTTPException(status_code=409, detail="Authentication is disabled")
    try:
        user = auth.create_bootstrap_user(body.username, body.password, body.email)
        token, session_user, expires_at = auth.create_session_for_user(user["id"])
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return _session_response(token, session_user, expires_at)


@router.post("/auth/login")
async def login(body: LoginRequest):
    if not auth.auth_enabled():
        raise HTTPException(status_code=409, detail="Authentication is disabled")
    try:
        token, user, expires_at = auth.create_session(body.identifier, body.password)
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=401, detail="Invalid username or password") from exc
    return _session_response(token, user, expires_at)


@router.post("/auth/logout")
async def logout(request: Request):
    auth.revoke_token(_request_token(request))
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie("aims2_auth_token", path="/")
    return response


@router.get("/auth/me")
async def me(request: Request):
    return {"user": _current_user(request)}


@router.get("/auth/users")
async def list_users(request: Request):
    user = _current_user(request)
    if not auth.is_site_admin(user):
        raise HTTPException(status_code=403, detail="Site administrator permission required")
    return {"users": auth.list_users()}


@router.post("/auth/users")
async def create_user(request: Request, body: BootstrapRequest):
    user = _current_user(request)
    if not auth.is_site_admin(user):
        raise HTTPException(status_code=403, detail="Site administrator permission required")
    try:
        created = auth.create_user(body.username, body.password, body.email)
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return {"user": created}


@router.get("/projects/{project_id}/members")
async def list_members(project_id: str, request: Request):
    _current_user(request)
    return {"project_id": project_id, "members": auth.list_project_members(project_id), "roles": list(auth.ROLES)}


@router.post("/projects/{project_id}/members")
async def add_member(project_id: str, body: MemberCreateRequest, request: Request):
    user = _current_user(request)
    if not auth.has_permission(auth.project_role(project_id, user["id"]), "members"):
        raise HTTPException(status_code=403, detail="Project owner permission required")
    try:
        member = auth.add_project_member(project_id, body.username, body.role)
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return {"project_id": project_id, "member": member}


@router.put("/projects/{project_id}/members/{user_id}")
async def update_member(project_id: str, user_id: str, body: MemberRoleRequest, request: Request):
    user = _current_user(request)
    if not auth.has_permission(auth.project_role(project_id, user["id"]), "members"):
        raise HTTPException(status_code=403, detail="Project owner permission required")
    try:
        member = auth.update_project_member(project_id, user_id, body.role)
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return {"project_id": project_id, "member": member}


@router.delete("/projects/{project_id}/members/{user_id}")
async def remove_member(project_id: str, user_id: str, request: Request):
    user = _current_user(request)
    if not auth.has_permission(auth.project_role(project_id, user["id"]), "members"):
        raise HTTPException(status_code=403, detail="Project owner permission required")
    try:
        auth.remove_project_member(project_id, user_id)
    except auth.AuthStoreError as exc:
        raise HTTPException(status_code=_error_status(exc), detail=str(exc)) from exc
    return {"project_id": project_id, "user_id": user_id, "status": "removed"}
