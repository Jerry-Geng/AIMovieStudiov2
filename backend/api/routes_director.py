"""Project-scoped AI director sessions.

The director is deliberately an advisory layer. It can persist conversations
and propose structured cards, but it has no code path that writes scenes,
assets, shots, timelines, queues, or generation jobs.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}

DirectorScope = Literal["project", "screenplay", "scene", "shot"]
DirectorCardKind = Literal["brief", "character", "scene", "shot", "prompt", "question", "checklist"]
DirectorCardStatus = Literal["proposed", "accepted", "rejected", "superseded"]


class DirectorContext(BaseModel):
    scope: DirectorScope = "project"
    focus: str = Field(default="", max_length=2_000)
    scene_ids: List[str] = Field(default_factory=list, max_length=128)
    shot_ids: List[str] = Field(default_factory=list, max_length=512)
    asset_ids: List[str] = Field(default_factory=list, max_length=512)


class DirectorMessage(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    role: Literal["user", "assistant", "system"]
    content: str = Field(max_length=20_000)
    card_ids: List[str] = Field(default_factory=list, max_length=32)
    created_at: str = ""


class DirectorCard(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: DirectorCardKind
    title: str = Field(min_length=1, max_length=256)
    payload: Dict[str, Any] = Field(default_factory=dict)
    status: DirectorCardStatus = "proposed"
    source_message_id: str = Field(min_length=1, max_length=128)
    created_at: str = ""
    updated_at: str = ""


class DirectorSession(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    project_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=256)
    context: DirectorContext = Field(default_factory=DirectorContext)
    messages: List[DirectorMessage] = Field(default_factory=list, max_length=500)
    cards: List[DirectorCard] = Field(default_factory=list, max_length=500)
    created_at: str = ""
    updated_at: str = ""


class DirectorSessionCreate(BaseModel):
    title: str = Field(default="导演会话", max_length=256)
    context: DirectorContext = Field(default_factory=DirectorContext)


class DirectorSessionUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=256)
    context: DirectorContext | None = None


class DirectorMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)


class DirectorCardDecision(BaseModel):
    status: Literal["accepted", "rejected"]


class DirectorCardDraft(BaseModel):
    kind: DirectorCardKind = "brief"
    title: str = Field(min_length=1, max_length=256)
    payload: Dict[str, Any] = Field(default_factory=dict)


class DirectorDraft(BaseModel):
    assistant_text: str = Field(min_length=1, max_length=20_000)
    cards: List[DirectorCardDraft] = Field(default_factory=list, max_length=20)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _sessions_path(project_id: str) -> Path:
    return _project_dir(project_id) / "director_sessions.json"


def _load_sessions(project_id: str) -> list[DirectorSession]:
    path = _sessions_path(project_id)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Director session file must contain a list")
        return [DirectorSession.model_validate(item) for item in raw]
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail="Director session data is invalid") from exc


def _save_sessions(project_id: str, sessions: list[DirectorSession]) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / "director_sessions.json"
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=".director-sessions-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump([session.model_dump(mode="json") for session in sessions], temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save director sessions") from exc


def _session_lock(project_id: str) -> asyncio.Lock:
    return _SESSION_LOCKS.setdefault(project_id, asyncio.Lock())


def _find_session(sessions: list[DirectorSession], session_id: str) -> DirectorSession:
    session = next((item for item in sessions if item.id == session_id), None)
    if session is None:
        raise HTTPException(status_code=404, detail="Director session not found")
    return session


def _fallback_director_reply(session: DirectorSession, content: str, reason: str | None = None) -> DirectorDraft:
    note = "当前使用本地结构化降级模式，建议仍需人工确认。"
    if reason:
        note += " 未调用外部模型。"
    return DirectorDraft(
        assistant_text=f"我已把这条创作意图整理成待确认方案：{content.strip()}\n{note}",
        cards=[DirectorCardDraft(
            kind="brief",
            title="导演建议（待确认）",
            payload={
                "request": content.strip(),
                "scope": session.context.scope,
                "focus": session.context.focus,
                "scene_ids": session.context.scene_ids,
                "shot_ids": session.context.shot_ids,
                "asset_ids": session.context.asset_ids,
                "next_steps": ["补充创作约束", "确认结构化方案", "由后续审批流程决定是否写入项目"],
                "safe_to_apply": False,
            },
        )],
    )


async def _generate_director_reply(session: DirectorSession, content: str) -> DirectorDraft:
    """Ask an optional model for JSON, falling back without mutating the project."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return _fallback_director_reply(session, content)

    history = [
        {"role": message.role if message.role in {"user", "assistant"} else "user", "content": message.content}
        for message in session.messages[-13:-1]
    ]
    system = (
        "You are an AI film director assistant. Return JSON only with this shape: "
        "{assistant_text:string,cards:[{kind:string,title:string,payload:object}]}. "
        "Allowed card kinds: brief, character, scene, shot, prompt, question, checklist. "
        "Cards are proposals only. Never claim to have changed a project, generated media, "
        "or started a paid task. Set payload.safe_to_apply=false. "
        f"Current context: {session.context.model_dump_json()}"
    )
    payload = {
        "model": os.getenv("DIRECTOR_MODEL", "gpt-4o-mini"),
        "temperature": 0.6,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, *history, {"role": "user", "content": content}],
    }
    endpoint = os.getenv("DIRECTOR_OPENAI_URL", "https://api.openai.com/v1/chat/completions")
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(endpoint, headers={"Authorization": f"Bearer {api_key}"}, json=payload)
            response.raise_for_status()
            result = response.json()
            raw_content = result["choices"][0]["message"]["content"]
            if not isinstance(raw_content, str):
                raise ValueError("Director model returned a non-text response")
            return DirectorDraft.model_validate(json.loads(raw_content))
    except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return _fallback_director_reply(session, content, reason="provider_error")


@router.get("/{project_id}/sessions", response_model=List[DirectorSession])
async def list_director_sessions(project_id: str):
    sessions = _load_sessions(project_id)
    return sorted(sessions, key=lambda item: item.updated_at or item.created_at, reverse=True)


@router.post("/{project_id}/sessions", response_model=DirectorSession, status_code=201)
async def create_director_session(project_id: str, request: DirectorSessionCreate):
    _project_dir(project_id)
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        now = _utc_now()
        session = DirectorSession(
            id=f"director-{uuid.uuid4().hex}",
            project_id=project_id,
            title=request.title.strip() or "导演会话",
            context=request.context,
            created_at=now,
            updated_at=now,
        )
        sessions.append(session)
        _save_sessions(project_id, sessions)
        return session


@router.get("/{project_id}/sessions/{session_id}", response_model=DirectorSession)
async def get_director_session(project_id: str, session_id: str):
    return _find_session(_load_sessions(project_id), session_id)


@router.patch("/{project_id}/sessions/{session_id}", response_model=DirectorSession)
async def update_director_session(project_id: str, session_id: str, request: DirectorSessionUpdate):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        updates = request.model_dump(exclude_unset=True)
        if "title" in updates:
            session.title = (updates["title"] or "").strip() or session.title
        if "context" in updates and updates["context"] is not None:
            session.context = DirectorContext.model_validate(updates["context"])
        session.updated_at = _utc_now()
        _save_sessions(project_id, sessions)
        return session


@router.post("/{project_id}/sessions/{session_id}/messages", response_model=DirectorSession)
async def send_director_message(project_id: str, session_id: str, request: DirectorMessageRequest):
    content = request.content.strip()
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.messages) >= 500:
            raise HTTPException(status_code=409, detail="Director session message limit reached")
        session.messages.append(DirectorMessage(
            id=f"message-{uuid.uuid4().hex}", role="user", content=content, created_at=_utc_now(),
        ))
        session.updated_at = _utc_now()
        _save_sessions(project_id, sessions)

    draft = await _generate_director_reply(session, content)
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.messages) >= 500 or len(session.cards) + len(draft.cards) > 500:
            raise HTTPException(status_code=409, detail="Director session history limit reached")
        now = _utc_now()
        assistant_id = f"message-{uuid.uuid4().hex}"
        cards = [DirectorCard(
            id=f"card-{uuid.uuid4().hex}",
            kind=card.kind,
            title=card.title,
            payload={**card.payload, "safe_to_apply": False},
            source_message_id=assistant_id,
            created_at=now,
            updated_at=now,
        ) for card in draft.cards]
        session.cards.extend(cards)
        session.messages.append(DirectorMessage(
            id=assistant_id,
            role="assistant",
            content=draft.assistant_text,
            card_ids=[card.id for card in cards],
            created_at=now,
        ))
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return session


@router.post("/{project_id}/sessions/{session_id}/cards/{card_id}/decision", response_model=DirectorSession)
async def decide_director_card(project_id: str, session_id: str, card_id: str, request: DirectorCardDecision):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        card = next((item for item in session.cards if item.id == card_id), None)
        if card is None:
            raise HTTPException(status_code=404, detail="Director card not found")
        if card.status != "proposed":
            raise HTTPException(status_code=409, detail="Only proposed director cards can be decided")
        card.status = request.status
        card.updated_at = _utc_now()
        session.updated_at = card.updated_at
        _save_sessions(project_id, sessions)
        return session
