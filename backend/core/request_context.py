"""Request-local actor context shared by auth middleware and the job ledger."""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any, Optional


_ACTOR: ContextVar[Optional[dict[str, str]]] = ContextVar("ai_movie_studio_actor", default=None)


def set_actor(value: Any) -> Token:
    actor = None
    if isinstance(value, dict):
        actor_id = value.get("id")
        username = value.get("username")
        if actor_id and username:
            actor = {"id": str(actor_id), "username": str(username)}
    return _ACTOR.set(actor)


def reset_actor(token: Token) -> None:
    _ACTOR.reset(token)


def get_actor() -> Optional[dict[str, str]]:
    actor = _ACTOR.get()
    return dict(actor) if actor else None
