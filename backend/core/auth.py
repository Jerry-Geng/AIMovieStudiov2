"""Small, file-backed authentication and project-role store.

The workstation is normally used as a single-user local application, so the
store deliberately has no external database dependency.  Authentication is
opt-in through ``AI_MOVIE_STUDIO_AUTH=1``; when it is not enabled all existing
routes keep their previous behaviour.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional


AUTH_STATE_FILE = Path(__file__).resolve().parent.parent / ".state" / "auth.json"
AUTH_VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
PASSWORD_ITERATIONS = 310_000
DEFAULT_TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
ROLES = ("owner", "editor", "generator", "reviewer", "viewer")
PERMISSIONS = ("read", "edit", "generate", "export", "members", "comment")

_STATE_LOCK = threading.RLock()


class AuthStoreError(ValueError):
    """A safe, user-facing auth-store validation error."""


def auth_enabled() -> bool:
    value = os.getenv("AI_MOVIE_STUDIO_AUTH", "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def token_ttl_seconds() -> int:
    raw = os.getenv("AI_MOVIE_STUDIO_AUTH_TTL_SECONDS", "").strip()
    try:
        value = int(raw) if raw else DEFAULT_TOKEN_TTL_SECONDS
    except ValueError:
        value = DEFAULT_TOKEN_TTL_SECONDS
    return max(300, min(value, 90 * 24 * 60 * 60))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _default_state() -> dict[str, Any]:
    return {"version": 1, "users": [], "memberships": {}, "sessions": {}}


def _load_state() -> dict[str, Any]:
    if not AUTH_STATE_FILE.exists():
        return _default_state()
    try:
        payload = json.loads(AUTH_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthStoreError("Authentication state is unreadable") from exc
    if not isinstance(payload, dict):
        raise AuthStoreError("Authentication state is invalid")
    state = _default_state()
    state.update(payload)
    for key in ("users", "memberships", "sessions"):
        if not isinstance(state.get(key), (list if key == "users" else dict)):
            raise AuthStoreError("Authentication state is invalid")
    return state


def _save_state(state: dict[str, Any]) -> None:
    parent = AUTH_STATE_FILE.parent
    parent.mkdir(parents=True, exist_ok=True)
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent, prefix=".auth-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(state, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(AUTH_STATE_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _normalize_username(username: str) -> str:
    value = str(username or "").strip()
    if not 3 <= len(value) <= 64 or any(char.isspace() for char in value):
        raise AuthStoreError("Username must be 3-64 characters without whitespace")
    return value


def _normalize_email(email: str) -> str:
    value = str(email or "").strip().lower()
    if len(value) > 254:
        raise AuthStoreError("Email is too long")
    return value


def _validate_password(password: str) -> str:
    value = str(password or "")
    if len(value) < 8:
        raise AuthStoreError("Password must be at least 8 characters")
    if len(value) > 4096:
        raise AuthStoreError("Password is too long")
    return value


def _password_hash(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def _password_matches(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations),
        )
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def _public_user(user: dict[str, Any], role: Optional[str] = None) -> dict[str, Any]:
    result = {
        "id": user["id"],
        "username": user["username"],
        "email": user.get("email", ""),
        "created_at": user.get("created_at", ""),
        "disabled": bool(user.get("disabled", False)),
    }
    if role is not None:
        result["role"] = role
    return result


def _find_user(state: dict[str, Any], identifier: str) -> Optional[dict[str, Any]]:
    normalized = str(identifier or "").strip().lower()
    for user in state["users"]:
        if user.get("username", "").lower() == normalized or user.get("email", "").lower() == normalized:
            return user
    return None


def _find_user_by_id(state: dict[str, Any], user_id: str) -> Optional[dict[str, Any]]:
    return next((item for item in state["users"] if item.get("id") == user_id), None)


def user_count() -> int:
    with _STATE_LOCK:
        return len(_load_state()["users"])


def bootstrap_required() -> bool:
    return user_count() == 0


def create_bootstrap_user(username: str, password: str, email: str = "") -> dict[str, Any]:
    username = _normalize_username(username)
    password = _validate_password(password)
    email = _normalize_email(email)
    with _STATE_LOCK:
        state = _load_state()
        if state["users"]:
            raise AuthStoreError("Bootstrap has already been completed")
        user = {
            "id": f"usr_{uuid.uuid4().hex}",
            "username": username,
            "email": email,
            "created_at": _iso(_now()),
            "password_hash": _password_hash(password),
            "disabled": False,
            "site_role": "admin",
        }
        state["users"].append(user)
        _save_state(state)
        return _public_user(user, "admin")


def create_user(username: str, password: str, email: str = "", site_role: str = "user") -> dict[str, Any]:
    username = _normalize_username(username)
    password = _validate_password(password)
    email = _normalize_email(email)
    if site_role not in {"admin", "user"}:
        raise AuthStoreError("Invalid site role")
    with _STATE_LOCK:
        state = _load_state()
        if _find_user(state, username) or (email and _find_user(state, email)):
            raise AuthStoreError("Username or email already exists")
        user = {
            "id": f"usr_{uuid.uuid4().hex}",
            "username": username,
            "email": email,
            "created_at": _iso(_now()),
            "password_hash": _password_hash(password),
            "disabled": False,
            "site_role": site_role,
        }
        state["users"].append(user)
        _save_state(state)
        return _public_user(user, site_role)


def list_users() -> list[dict[str, Any]]:
    with _STATE_LOCK:
        state = _load_state()
        return [_public_user(user, user.get("site_role", "user")) for user in state["users"]]


def create_session(identifier: str, password: str) -> tuple[str, dict[str, Any], str]:
    with _STATE_LOCK:
        state = _load_state()
        user = _find_user(state, identifier)
        if not user or user.get("disabled") or not _password_matches(password, user.get("password_hash", "")):
            raise AuthStoreError("Invalid username or password")
        token = secrets.token_urlsafe(32)
        expires_at = _now() + timedelta(seconds=token_ttl_seconds())
        state["sessions"][hash_token(token)] = {
            "user_id": user["id"],
            "created_at": _iso(_now()),
            "expires_at": _iso(expires_at),
        }
        _save_state(state)
        return token, _public_user(user, user.get("site_role", "user")), _iso(expires_at)


def create_session_for_user(user_id: str) -> tuple[str, dict[str, Any], str]:
    with _STATE_LOCK:
        state = _load_state()
        user = _find_user_by_id(state, user_id)
        if not user or user.get("disabled"):
            raise AuthStoreError("User is unavailable")
        token = secrets.token_urlsafe(32)
        expires_at = _now() + timedelta(seconds=token_ttl_seconds())
        state["sessions"][hash_token(token)] = {
            "user_id": user["id"],
            "created_at": _iso(_now()),
            "expires_at": _iso(expires_at),
        }
        _save_state(state)
        return token, _public_user(user, user.get("site_role", "user")), _iso(expires_at)


def hash_token(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def user_from_token(token: Optional[str]) -> Optional[dict[str, Any]]:
    if not token:
        return None
    with _STATE_LOCK:
        state = _load_state()
        session = state["sessions"].get(hash_token(token))
        if not session:
            return None
        try:
            expired = datetime.fromisoformat(session["expires_at"]) <= _now()
        except (KeyError, TypeError, ValueError):
            expired = True
        user = _find_user_by_id(state, session.get("user_id", ""))
        if expired or not user or user.get("disabled"):
            state["sessions"].pop(hash_token(token), None)
            _save_state(state)
            return None
        return _public_user(user, user.get("site_role", "user"))


def revoke_token(token: Optional[str]) -> None:
    if not token:
        return
    with _STATE_LOCK:
        state = _load_state()
        if state["sessions"].pop(hash_token(token), None) is not None:
            _save_state(state)


def _raw_user(user_id: str) -> Optional[dict[str, Any]]:
    with _STATE_LOCK:
        return _find_user(_load_state(), user_id) if "@" in user_id else _find_user_by_id(_load_state(), user_id)


def user_by_id(user_id: str) -> Optional[dict[str, Any]]:
    with _STATE_LOCK:
        state = _load_state()
        user = _find_user_by_id(state, user_id)
        return _public_user(user, user.get("site_role", "user")) if user else None


def is_site_admin(user: Optional[dict[str, Any]]) -> bool:
    return bool(user and user.get("role") == "admin")


def _membership_map(state: dict[str, Any], project_id: str) -> dict[str, str]:
    value = state["memberships"].setdefault(project_id, {})
    if not isinstance(value, dict):
        value = {}
        state["memberships"][project_id] = value
    return value


def project_role(project_id: str, user_id: str) -> Optional[str]:
    with _STATE_LOCK:
        state = _load_state()
        user = _find_user_by_id(state, user_id)
        if user and user.get("site_role") == "admin":
            return "admin"
        return _membership_map(state, project_id).get(user_id)


def has_permission(role: Optional[str], permission: str) -> bool:
    if role == "admin":
        return True
    allowed = {
        "owner": {"read", "edit", "generate", "export", "members", "comment"},
        "editor": {"read", "edit", "generate", "export", "comment"},
        "generator": {"read", "generate"},
        "reviewer": {"read", "comment"},
        "viewer": {"read"},
    }
    return permission in allowed.get(role or "", set())


def can_access_project(project_id: str, user: Optional[dict[str, Any]], permission: str = "read") -> bool:
    if not user:
        return False
    return has_permission(project_role(project_id, user["id"]), permission)


def accessible_project_ids(user: Optional[dict[str, Any]]) -> Optional[set[str]]:
    if not user:
        return set()
    if is_site_admin(user):
        return None
    with _STATE_LOCK:
        state = _load_state()
        result: set[str] = set()
        for project_id, members in state["memberships"].items():
            if isinstance(members, dict) and has_permission(members.get(user["id"]), "read"):
                result.add(project_id)
        return result


def ensure_project_owner(project_id: str, user_id: Optional[str]) -> None:
    if not user_id:
        return
    with _STATE_LOCK:
        state = _load_state()
        members = _membership_map(state, project_id)
        if user_id not in members:
            members[user_id] = "owner"
            _save_state(state)


def list_project_members(project_id: str) -> list[dict[str, Any]]:
    with _STATE_LOCK:
        state = _load_state()
        members = _membership_map(state, project_id)
        result = []
        for user_id, role in members.items():
            user = _find_user_by_id(state, user_id)
            if user:
                result.append({**_public_user(user), "role": role})
        return sorted(result, key=lambda item: (item["role"] != "owner", item["username"].lower()))


def add_project_member(project_id: str, identifier: str, role: str) -> dict[str, Any]:
    if role not in ROLES:
        raise AuthStoreError("Invalid project role")
    with _STATE_LOCK:
        state = _load_state()
        user = _find_user_by_id(state, identifier) or _find_user(state, identifier)
        if not user:
            raise AuthStoreError("User not found")
        members = _membership_map(state, project_id)
        members[user["id"]] = role
        _save_state(state)
        return {**_public_user(user), "role": role}


def update_project_member(project_id: str, user_id: str, role: str) -> dict[str, Any]:
    if role not in ROLES:
        raise AuthStoreError("Invalid project role")
    with _STATE_LOCK:
        state = _load_state()
        members = _membership_map(state, project_id)
        if user_id not in members:
            raise AuthStoreError("Project member not found")
        if members[user_id] == "owner" and role != "owner":
            owner_count = sum(value == "owner" for value in members.values())
            if owner_count <= 1:
                raise AuthStoreError("A project must keep one owner")
        user = _find_user_by_id(state, user_id)
        if not user:
            raise AuthStoreError("User not found")
        members[user_id] = role
        _save_state(state)
        return {**_public_user(user), "role": role}


def remove_project_member(project_id: str, user_id: str) -> None:
    with _STATE_LOCK:
        state = _load_state()
        members = _membership_map(state, project_id)
        if user_id not in members:
            raise AuthStoreError("Project member not found")
        if members[user_id] == "owner" and sum(value == "owner" for value in members.values()) <= 1:
            raise AuthStoreError("A project must keep one owner")
        del members[user_id]
        _save_state(state)


def find_project_for_shot(shot_id: str) -> Optional[str]:
    """Resolve a body-only shot request without reading any media content."""
    if not shot_id or not AUTH_VAULT_DIR.exists():
        return None
    for project_dir in AUTH_VAULT_DIR.iterdir():
        if not project_dir.is_dir():
            continue
        shots_file = project_dir / "shots.json"
        if not shots_file.exists():
            continue
        try:
            shots = json.loads(shots_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(shots, list) and any(isinstance(shot, dict) and shot.get("id") == shot_id for shot in shots):
            return project_dir.name
    return None
