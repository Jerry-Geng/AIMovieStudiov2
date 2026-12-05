"""Small security helpers for keeping credentials out of persisted metadata."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlsplit, urlunsplit


_SENSITIVE_FIELD_NAMES = {
    "api_key",
    "api_token",
    "access_token",
    "refresh_token",
    "auth_token",
    "authorization",
    "password",
    "secret",
    "credential",
    "credentials",
    "key",
    "token",
    "bearer",
    "cookie",
    "session",
}
_REDACTED = "[REDACTED]"


def _normalise_field_name(name: Any) -> str:
    return str(name).strip().lower().replace("-", "_")


def is_sensitive_field(name: Any) -> bool:
    normalized = _normalise_field_name(name)
    return normalized in _SENSITIVE_FIELD_NAMES or any(
        normalized.endswith(suffix)
        for suffix in ("_api_key", "_api_token", "_access_token", "_refresh_token", "_auth_token", "_password", "_secret")
    )


def _redact_environment_secrets(value: str) -> str:
    """Remove currently loaded provider secrets from scalar error/text values."""

    redacted = value
    for env_name in (
        "FAL_KEY",
        "REPLICATE_API_TOKEN",
        "OPENAI_API_KEY",
        "COMFY_AUTH_TOKEN",
        "DIRECTOR_SKILL_TOKEN",
    ):
        secret = os.getenv(env_name, "")
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, _REDACTED)
    return redacted


def redact_sensitive(value: Any) -> Any:
    """Recursively redact credential-like fields without changing other metadata."""

    if isinstance(value, str):
        return _redact_environment_secrets(value)
    if isinstance(value, dict):
        return {
            key: _REDACTED if is_sensitive_field(key) and item is not None else redact_sensitive(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive(item) for item in value)
    return value


def public_endpoint(value: str | None) -> str | None:
    """Return an endpoint suitable for UI/status output, without query/userinfo."""

    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme and parsed.netloc:
            host = parsed.hostname or ""
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            if parsed.port:
                host = f"{host}:{parsed.port}"
            return urlunsplit((parsed.scheme, host, parsed.path.rstrip("/"), "", ""))
    except ValueError:
        pass
    return value.split("?", 1)[0].split("#", 1)[0]


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-3:]}"
