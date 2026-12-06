"""Conversation-first novel adaptation workspace.

This route owns project-local creation sessions and delegates text generation to
an explicitly configured model adapter. Model output is stored as conversation
messages only; screenplay, asset, and shot mutations remain separate approval
steps.
"""

from __future__ import annotations

import json
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api import routes_source_text
from api.routes_shots import _vault_write_lock
from core.creation_llm import CreationLLMConfig, CreationLLMError, chat_completion


router = APIRouter()
MAX_SESSION_MESSAGES = 100
DEFAULT_CONTEXT_CHARS = 12000
MAX_CONTEXT_CHARS = 30000


class CreationSessionCreateRequest(BaseModel):
    title: str = Field(default="新建创作对话", max_length=300)
    source_id: Optional[str] = Field(default=None, max_length=100)
    chapter_id: Optional[str] = Field(default=None, max_length=100)
    system_instruction: str = Field(default="", max_length=4000)


class CreationMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    source_id: Optional[str] = Field(default=None, max_length=100)
    chapter_id: Optional[str] = Field(default=None, max_length=100)
    context_chars: int = Field(default=DEFAULT_CONTEXT_CHARS, ge=1000, le=MAX_CONTEXT_CHARS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_dir(project_id: str) -> Path:
    # Keep project validation and the storage root identical to the source text
    # library so a session cannot point outside the project vault.
    return routes_source_text._project_dir(project_id)


def _sessions_path(project_dir: Path) -> Path:
    return project_dir / "creation_sessions.json"


def _read_sessions(project_dir: Path) -> list[dict[str, Any]]:
    path = _sessions_path(project_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read creation sessions: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("sessions"), list):
        return []
    return [item for item in payload["sessions"] if isinstance(item, dict) and item.get("session_id")]


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_sessions(project_dir: Path, sessions: list[dict[str, Any]]) -> None:
    _atomic_write(_sessions_path(project_dir), {"version": 1, "sessions": sessions})


def _public_session(session: dict[str, Any]) -> dict[str, Any]:
    return dict(session)


def _find_session(project_dir: Path, session_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"session-[a-f0-9]{24}", session_id):
        raise HTTPException(status_code=400, detail="Invalid creation session id")
    session = next((item for item in _read_sessions(project_dir) if item.get("session_id") == session_id), None)
    if session is None:
        raise HTTPException(status_code=404, detail="Creation session not found")
    return session


def _clip_context(text: str, max_chars: int) -> str:
    text = text.strip()
    if len(text) <= max_chars:
        return text
    head = max(1, int(max_chars * 0.7))
    tail = max(1, max_chars - head)
    return f"{text[:head]}\n\n……（中间原文已省略）……\n\n{text[-tail:]}"


def _load_context(project_dir: Path, source_id: Optional[str], chapter_id: Optional[str], max_chars: int) -> tuple[str, dict[str, Any] | None]:
    if not source_id:
        return "", None
    record = routes_source_text._find_source(project_dir, source_id)
    path = routes_source_text._source_path(project_dir, record)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read source text: {exc}") from exc
    chapter = None
    if chapter_id:
        chapter = next((item for item in record.get("chapters", []) if item.get("chapter_id") == chapter_id), None)
        if chapter is None:
            raise HTTPException(status_code=404, detail="Source text chapter not found")
        text = text[int(chapter["start_char"]):int(chapter["end_char"])]
    return _clip_context(text, max_chars), {"source_id": source_id, "chapter_id": chapter_id, "char_count": len(text)}


def _model_messages(session: dict[str, Any], user_content: str, context: str, context_meta: dict[str, Any] | None) -> list[dict[str, str]]:
    instruction = session.get("system_instruction") or ""
    system = (
        "你是影视改编工作台中的中文创作助手。你要基于用户提供的原文上下文进行讨论，"
        "区分原文事实、合理推断和创作建议；不擅自把建议写入项目。需要改编时，先给出可审阅的候选方案。"
    )
    if instruction:
        system += f"\n\n本会话额外要求：{instruction}"
    if context:
        source_label = ""
        if context_meta:
            source_label = f"（source_id={context_meta.get('source_id')}, chapter_id={context_meta.get('chapter_id') or '全文'}）"
        system += f"\n\n以下是本轮只读原文上下文{source_label}：\n---\n{context}\n---"

    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    history = session.get("messages", [])
    for item in history[-12:]:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content[-12000:]})
    messages.append({"role": "user", "content": user_content.strip()})
    return messages


@router.get("/{project_id}/config")
async def get_creation_config(project_id: str):
    _project_dir(project_id)
    return {"project_id": project_id, "llm": CreationLLMConfig.from_env().public_dict()}


@router.get("/{project_id}/sessions")
async def list_creation_sessions(project_id: str):
    project_dir = _project_dir(project_id)
    sessions = [_public_session(item) for item in _read_sessions(project_dir)]
    sessions.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
    return {"project_id": project_id, "sessions": sessions}


@router.post("/{project_id}/sessions", status_code=201)
async def create_creation_session(project_id: str, request: CreationSessionCreateRequest):
    project_dir = _project_dir(project_id)
    if request.source_id:
        routes_source_text._find_source(project_dir, request.source_id)
    now = _now()
    session = {
        "session_id": f"session-{uuid.uuid4().hex[:24]}",
        "project_id": project_id,
        "title": request.title.strip() or "新建创作对话",
        "source_id": request.source_id,
        "chapter_id": request.chapter_id,
        "system_instruction": request.system_instruction.strip(),
        "provider_conversation_id": None,
        "messages": [],
        "created_at": now,
        "updated_at": now,
    }
    async with _vault_write_lock():
        sessions = _read_sessions(project_dir)
        _write_sessions(project_dir, [*sessions, session])
    return {"project_id": project_id, "session": _public_session(session)}


@router.get("/{project_id}/sessions/{session_id}")
async def get_creation_session(project_id: str, session_id: str):
    project_dir = _project_dir(project_id)
    return {"project_id": project_id, "session": _public_session(_find_session(project_dir, session_id))}


@router.post("/{project_id}/sessions/{session_id}/messages")
async def send_creation_message(project_id: str, session_id: str, request: CreationMessageRequest):
    project_dir = _project_dir(project_id)
    session = _find_session(project_dir, session_id)
    source_id = request.source_id or session.get("source_id")
    chapter_id = request.chapter_id if request.chapter_id is not None else session.get("chapter_id")
    context, context_meta = _load_context(project_dir, source_id, chapter_id, request.context_chars)
    messages = _model_messages(session, request.content, context, context_meta)
    try:
        reply = chat_completion(
            messages,
            session_id=session_id,
            provider_conversation_id=session.get("provider_conversation_id"),
        )
    except CreationLLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc

    now = _now()
    user_message = {
        "message_id": f"message-{uuid.uuid4().hex[:24]}",
        "role": "user",
        "content": request.content.strip(),
        "source_id": source_id,
        "chapter_id": chapter_id,
        "created_at": now,
    }
    assistant_message = {
        "message_id": f"message-{uuid.uuid4().hex[:24]}",
        "role": "assistant",
        "content": reply.content,
        "provider": reply.provider,
        "model": reply.model,
        "usage": reply.usage,
        "created_at": now,
    }
    async with _vault_write_lock():
        sessions = _read_sessions(project_dir)
        stored = next((item for item in sessions if item.get("session_id") == session_id), None)
        if stored is None:
            raise HTTPException(status_code=404, detail="Creation session not found")
        stored["messages"] = [*stored.get("messages", []), user_message, assistant_message][-MAX_SESSION_MESSAGES:]
        stored["source_id"] = source_id
        stored["chapter_id"] = chapter_id
        if reply.conversation_id:
            stored["provider_conversation_id"] = reply.conversation_id
        stored["updated_at"] = now
        _write_sessions(project_dir, sessions)
        result_session = _public_session(stored)
    return {"project_id": project_id, "session": result_session, "message": assistant_message, "context": context_meta}
