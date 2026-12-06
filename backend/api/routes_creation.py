"""Conversation-first novel adaptation workspace.

This route owns project-local creation sessions and delegates text generation to
an explicitly configured model adapter. Model output is stored as conversation
messages only; screenplay, asset, and shot mutations remain separate approval
steps.
"""

from __future__ import annotations

import json
import copy
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from api import routes_scenes, routes_shots, routes_source_text
from api.routes_shots import _vault_write_lock
from core.creation_llm import CreationLLMConfig, CreationLLMError, chat_completion
from core.schemas.scene import SceneCreateRequest, SceneLighting, SceneMood, SceneTimeOfDay
from core.schemas.shot import ShotCreateRequest, ShotType


router = APIRouter()
MAX_SESSION_MESSAGES = 100
DEFAULT_CONTEXT_CHARS = 12000
MAX_CONTEXT_CHARS = 30000
MAX_DRAFT_SCENES = 100
MAX_DRAFT_SHOTS_PER_SCENE = 30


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


class ScreenplayDraftRequest(BaseModel):
    source_id: Optional[str] = Field(default=None, max_length=100)
    chapter_id: Optional[str] = Field(default=None, max_length=100)
    instruction: str = Field(default="将这一段改编为可拍摄的影视分场草稿。", max_length=8000)
    scene_count: int = Field(default=3, ge=1, le=MAX_DRAFT_SCENES)
    shots_per_scene: int = Field(default=4, ge=1, le=MAX_DRAFT_SHOTS_PER_SCENE)
    context_chars: int = Field(default=DEFAULT_CONTEXT_CHARS, ge=1000, le=MAX_CONTEXT_CHARS)


class ScreenplaySceneRegenerateRequest(BaseModel):
    source_id: Optional[str] = Field(default=None, max_length=100)
    chapter_id: Optional[str] = Field(default=None, max_length=100)
    instruction: str = Field(default="只重新设计这一场，保留与前后场景的连续性。", max_length=8000)
    shots_per_scene: int = Field(default=4, ge=1, le=MAX_DRAFT_SHOTS_PER_SCENE)
    context_chars: int = Field(default=DEFAULT_CONTEXT_CHARS, ge=1000, le=MAX_CONTEXT_CHARS)


class ScreenplayDraftDecisionRequest(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)


class ScreenplayDraftApplyRequest(BaseModel):
    scene_numbers: Optional[list[int]] = Field(default=None, max_length=100)
    expected_revision: Optional[int] = Field(default=None, ge=1)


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


def _drafts_path(project_dir: Path) -> Path:
    return project_dir / "creation_screenplay_drafts.json"


def _read_drafts(project_dir: Path) -> list[dict[str, Any]]:
    path = _drafts_path(project_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read screenplay drafts: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("drafts"), list):
        return []
    return [item for item in payload["drafts"] if isinstance(item, dict) and item.get("draft_id")]


def _write_drafts(project_dir: Path, drafts: list[dict[str, Any]]) -> None:
    _atomic_write(_drafts_path(project_dir), {"version": 1, "drafts": drafts})


def _find_draft(project_dir: Path, draft_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"draft-[a-f0-9]{24}", draft_id):
        raise HTTPException(status_code=400, detail="Invalid screenplay draft id")
    draft = next((item for item in _read_drafts(project_dir) if item.get("draft_id") == draft_id), None)
    if draft is None:
        raise HTTPException(status_code=404, detail="Screenplay draft not found")
    return draft


def _extract_json_object(content: str) -> dict[str, Any]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            raise CreationLLMError("creation_draft_invalid", "模型没有返回可解析的剧本 JSON", status_code=502)
        try:
            payload = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError as exc:
            raise CreationLLMError("creation_draft_invalid", "模型返回的剧本 JSON 格式无效", status_code=502) from exc
    if not isinstance(payload, dict):
        raise CreationLLMError("creation_draft_invalid", "模型返回的剧本草稿不是对象", status_code=502)
    return payload


def _text(value: Any, fallback: str = "") -> str:
    return str(value).strip() if value is not None else fallback


def _normalize_dialogue(value: Any) -> list[dict[str, str]]:
    if isinstance(value, str) and value.strip():
        return [{"character": "旁白", "parenthetical": "", "text": value.strip()[:4000]}]
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    for item in value[:30]:
        if isinstance(item, dict):
            text = _text(item.get("text") or item.get("dialogue"))
            if text:
                result.append({
                    "character": _text(item.get("character"), "未命名角色")[:120],
                    "parenthetical": _text(item.get("parenthetical"))[:300],
                    "text": text[:4000],
                })
    return result


def _normalize_screenplay_draft(payload: dict[str, Any], source_id: Optional[str], chapter_id: Optional[str], scene_limit: int, shot_limit: int) -> dict[str, Any]:
    root = payload.get("draft") if isinstance(payload.get("draft"), dict) else payload
    raw_scenes = root.get("scenes") if isinstance(root, dict) else None
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise CreationLLMError("creation_draft_invalid", "剧本草稿缺少 scenes 数组", status_code=502)
    if len(raw_scenes) > scene_limit:
        raw_scenes = raw_scenes[:scene_limit]

    scenes: list[dict[str, Any]] = []
    for scene_index, raw_scene in enumerate(raw_scenes, start=1):
        if not isinstance(raw_scene, dict):
            continue
        heading = _text(raw_scene.get("heading") or raw_scene.get("slugline") or raw_scene.get("name"), f"INT. 未知地点 - DAY")[:300]
        raw_shots = raw_scene.get("shots")
        if not isinstance(raw_shots, list) or not raw_shots:
            raw_shots = [{"shot_type": "medium", "description": raw_scene.get("action") or raw_scene.get("description") or ""}]
        shots: list[dict[str, Any]] = []
        for shot_index, raw_shot in enumerate(raw_shots[:shot_limit], start=1):
            if not isinstance(raw_shot, dict):
                continue
            action = _text(raw_shot.get("action") or raw_shot.get("description"))[:6000]
            shots.append({
                "shot_number": shot_index,
                "shot_type": _text(raw_shot.get("shot_type"), "medium")[:80],
                "description": _text(raw_shot.get("description") or action)[:6000],
                "action": action,
                "dialogue": _normalize_dialogue(raw_shot.get("dialogue")),
                "transition": _text(raw_shot.get("transition"))[:120],
                "source_quote": _text(raw_shot.get("source_quote") or raw_shot.get("source_excerpt"))[:2000],
            })
        if not shots:
            continue
        scenes.append({
            "scene_number": scene_index,
            "heading": heading,
            "location": _text(raw_scene.get("location"))[:300],
            "time_of_day": _text(raw_scene.get("time_of_day"))[:80],
            "action": _text(raw_scene.get("action") or raw_scene.get("description"))[:6000],
            "source_quote": _text(raw_scene.get("source_quote") or raw_scene.get("source_excerpt"))[:2000],
            "characters": [_text(item)[:120] for item in raw_scene.get("characters", [])[:50] if _text(item)] if isinstance(raw_scene.get("characters"), list) else [],
            "shots": shots,
        })
    if not scenes:
        raise CreationLLMError("creation_draft_invalid", "剧本草稿没有有效场景", status_code=502)
    return {
        "title": _text(root.get("title"), "未命名改编剧本")[:300],
        "logline": _text(root.get("logline"))[:2000],
        "source": {"source_id": source_id, "chapter_id": chapter_id},
        "scenes": scenes,
    }


def _screenplay_draft_messages(session: dict[str, Any], instruction: str, context: str, context_meta: dict[str, Any] | None, scene_count: int, shots_per_scene: int) -> list[dict[str, str]]:
    messages = _model_messages(session, instruction, context, context_meta)
    messages[0]["content"] += (
        "\n\n本轮必须只返回 JSON，不要 Markdown 代码围栏，不要解释。JSON 结构必须为："
        "{\"title\":string,\"logline\":string,\"scenes\":[{\"heading\":string,"
        "\"location\":string,\"time_of_day\":string,\"action\":string,"
        "\"source_quote\":string,\"characters\":[string],\"shots\":[{"
        "\"shot_type\":string,\"description\":string,\"action\":string,"
        "\"dialogue\":[{\"character\":string,\"parenthetical\":string,\"text\":string}],"
        "\"transition\":string,\"source_quote\":string}]}]}. "
        f"场景数量不超过 {scene_count}，每场镜头数量不超过 {shots_per_scene}；source_quote 必须引用或概括本轮原文范围，"
        "不确定时写空字符串，不要编造原文引用。"
    )
    return messages


def _revision_content(draft: dict[str, Any], revision: int) -> dict[str, Any]:
    if revision == int(draft.get("revision", 1)):
        return draft["content"]
    item = next((item for item in draft.get("revisions", []) if int(item.get("revision", 0)) == revision), None)
    if not item or not isinstance(item.get("content"), dict):
        raise HTTPException(status_code=404, detail="Screenplay draft revision not found")
    return item["content"]


def _draft_diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    before_scenes = {int(scene.get("scene_number", index)): scene for index, scene in enumerate(before.get("scenes", []), start=1) if isinstance(scene, dict)}
    after_scenes = {int(scene.get("scene_number", index)): scene for index, scene in enumerate(after.get("scenes", []), start=1) if isinstance(scene, dict)}
    changes: list[dict[str, Any]] = []
    for number in sorted(set(before_scenes) | set(after_scenes)):
        old = before_scenes.get(number)
        new = after_scenes.get(number)
        if old != new:
            changes.append({"scene_number": number, "before": old, "after": new})
    if before.get("title") != after.get("title") or before.get("logline") != after.get("logline"):
        changes.insert(0, {"scene_number": None, "before": {"title": before.get("title"), "logline": before.get("logline")}, "after": {"title": after.get("title"), "logline": after.get("logline")}})
    return changes


def _enum_or_default(enum_type: Any, value: Any, default: Any) -> Any:
    candidate = _text(value).lower().replace(" ", "_")
    for item in enum_type:
        if item.value == candidate:
            return item
    return default


def _shot_type(value: Any) -> ShotType:
    aliases = {
        "close-up": "close_up", "close up": "close_up", "cu": "close_up",
        "extreme close-up": "extreme_close_up", "extreme close up": "extreme_close_up", "ecu": "extreme_close_up",
        "wide shot": "wide", "ws": "wide", "medium shot": "medium", "ms": "medium",
        "two shot": "two_shot", "ots": "over_the_shoulder", "over the shoulder": "over_the_shoulder",
    }
    candidate = _text(value, "medium").lower().replace("_", " ")
    candidate = aliases.get(candidate, candidate.replace(" ", "_"))
    try:
        return ShotType(candidate)
    except ValueError:
        return ShotType.MEDIUM


def _breakdown_for_scene(scene: dict[str, Any], source_id: Optional[str], chapter_id: Optional[str]) -> list[dict[str, Any]]:
    breakdown: list[dict[str, Any]] = []
    for index, shot in enumerate(scene.get("shots", [])):
        dialogue_blocks = shot.get("dialogue") if isinstance(shot.get("dialogue"), list) else []
        dialogue_text = "\n".join(
            f"{_text(item.get('character'), '未命名角色')}：{_text(item.get('text'))}"
            for item in dialogue_blocks if isinstance(item, dict) and _text(item.get("text"))
        )
        action = _text(shot.get("action") or shot.get("description"))
        breakdown.append({
            "scene_index": scene.get("scene_number", 1),
            "shot_type": _shot_type(shot.get("shot_type")).value,
            "name": f"第 {scene.get('scene_number', 1)} 场·镜头 {index + 1}",
            "description": _text(shot.get("description") or action),
            "action": action,
            "action_lines": [action] if action else [],
            "dialogue": dialogue_text,
            "dialogue_blocks": dialogue_blocks,
            "transition": _text(shot.get("transition")) or None,
            "visual_direction": _text(shot.get("description") or action),
            "character_asset_ids": [],
            "prop_asset_ids": [],
            "imported_source": {
                "source_id": source_id,
                "chapter_id": chapter_id,
                "source_quote": _text(shot.get("source_quote")),
            },
        })
    return breakdown


def _application_key(draft_id: str, revision: int, scene_number: int) -> str:
    return f"{draft_id}:r{revision}:scene{scene_number}"


async def _apply_one_scene(
    project_id: str,
    draft: dict[str, Any],
    scene: dict[str, Any],
    now: str,
) -> dict[str, Any]:
    source_id = draft.get("source_id")
    chapter_id = draft.get("chapter_id")
    scene_number = int(scene.get("scene_number", 1))
    heading = _text(scene.get("heading"), f"INT. 未知地点 - DAY")
    location = _text(scene.get("location")) or heading
    name = f"{draft.get('content', {}).get('title', '改编剧本')} · 第 {scene_number} 场"
    scene_request = SceneCreateRequest(
        project_id=project_id,
        name=name[:300],
        description=_text(scene.get("action"))[:6000] or None,
        time_of_day=_enum_or_default(SceneTimeOfDay, scene.get("time_of_day"), SceneTimeOfDay.DAY),
        mood=SceneMood.NEUTRAL,
        lighting=SceneLighting.NATURAL,
    )
    created_scene = await routes_scenes.create_scene(scene_request)
    breakdown = _breakdown_for_scene(scene, source_id, chapter_id)
    updated_scene = await routes_scenes.update_scene(project_id, created_scene["id"], {
        "screenplay_location": location[:300],
        "screenplay_heading": heading[:300],
        "script_breakdown": breakdown,
        "creation_draft_id": draft.get("draft_id"),
        "creation_draft_revision": draft.get("revision", 1),
        "creation_source_id": source_id,
        "creation_chapter_id": chapter_id,
    })

    shot_ids: list[str] = []
    for index, shot in enumerate(scene.get("shots", [])):
        shot_request = ShotCreateRequest(
            project_id=project_id,
            scene_id=created_scene["id"],
            name=f"第 {scene_number} 场·镜头 {index + 1}",
            shot_type=_shot_type(shot.get("shot_type")),
            description=_text(shot.get("description") or shot.get("action"))[:6000],
            script_breakdown_index=index,
        )
        created_shot = await routes_shots.create_shot(shot_request)
        shot_ids.append(created_shot["id"])
    updated_scene = await routes_scenes.update_scene(project_id, created_scene["id"], {
        "shot_ids": shot_ids,
        "updated_at": now,
    })
    return {
        "scene_number": scene_number,
        "scene_id": created_scene["id"],
        "shot_ids": shot_ids,
        "scene": updated_scene,
        "application_key": _application_key(str(draft.get("draft_id")), int(draft.get("revision", 1)), scene_number),
    }


@router.get("/{project_id}/config")
async def get_creation_config(project_id: str, probe: bool = Query(default=True)):
    _project_dir(project_id)
    config = CreationLLMConfig.from_env()
    public = config.public_dict()
    public.update(config.probe() if probe else {"available": None, "status": "not_probed"})
    return {"project_id": project_id, "llm": public}


@router.get("/{project_id}/drafts")
async def list_screenplay_drafts(project_id: str, session_id: Optional[str] = Query(default=None, max_length=100)):
    project_dir = _project_dir(project_id)
    drafts = _read_drafts(project_dir)
    if session_id:
        drafts = [item for item in drafts if item.get("session_id") == session_id]
    drafts.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
    return {"project_id": project_id, "drafts": drafts}


@router.get("/{project_id}/drafts/{draft_id}")
async def get_screenplay_draft(project_id: str, draft_id: str):
    project_dir = _project_dir(project_id)
    return {"project_id": project_id, "draft": _find_draft(project_dir, draft_id)}


@router.get("/{project_id}/drafts/{draft_id}/diff")
async def diff_screenplay_draft(
    project_id: str,
    draft_id: str,
    from_revision: int = Query(1, ge=1),
    to_revision: Optional[int] = Query(default=None, ge=1),
):
    project_dir = _project_dir(project_id)
    draft = _find_draft(project_dir, draft_id)
    target_revision = int(to_revision or draft.get("revision", 1))
    before = _revision_content(draft, from_revision)
    after = _revision_content(draft, target_revision)
    return {
        "project_id": project_id,
        "draft_id": draft_id,
        "from_revision": from_revision,
        "to_revision": target_revision,
        "changes": _draft_diff(before, after),
    }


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


@router.post("/{project_id}/sessions/{session_id}/screenplay-drafts", status_code=201)
async def create_screenplay_draft(project_id: str, session_id: str, request: ScreenplayDraftRequest):
    project_dir = _project_dir(project_id)
    session = _find_session(project_dir, session_id)
    source_id = request.source_id or session.get("source_id")
    chapter_id = request.chapter_id if request.chapter_id is not None else session.get("chapter_id")
    context, context_meta = _load_context(project_dir, source_id, chapter_id, request.context_chars)
    if not context:
        raise HTTPException(status_code=422, detail={"code": "creation_source_required", "message": "生成剧本草稿前请先选择原文或章节"})
    messages = _screenplay_draft_messages(session, request.instruction, context, context_meta, request.scene_count, request.shots_per_scene)
    try:
        reply = chat_completion(
            messages,
            session_id=session_id,
            provider_conversation_id=session.get("provider_conversation_id"),
        )
        payload = _extract_json_object(reply.content)
        normalized = _normalize_screenplay_draft(payload, source_id, chapter_id, request.scene_count, request.shots_per_scene)
    except CreationLLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc

    now = _now()
    draft = {
        "draft_id": f"draft-{uuid.uuid4().hex[:24]}",
        "project_id": project_id,
        "session_id": session_id,
        "source_id": source_id,
        "chapter_id": chapter_id,
        "status": "pending",
        "instruction": request.instruction.strip(),
        "provider": reply.provider,
        "model": reply.model,
        "usage": reply.usage,
        "content": normalized,
        "revision": 1,
        "revisions": [{"revision": 1, "reason": "initial", "created_at": now, "content": normalized}],
        "created_at": now,
        "updated_at": now,
    }
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        _write_drafts(project_dir, [*drafts, draft])
    return {"project_id": project_id, "draft": draft}


@router.post("/{project_id}/drafts/{draft_id}/approve")
async def approve_screenplay_draft(project_id: str, draft_id: str, request: ScreenplayDraftDecisionRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        draft = next((item for item in drafts if item.get("draft_id") == draft_id), None)
        if draft is None:
            raise HTTPException(status_code=404, detail="Screenplay draft not found")
        current_revision = int(draft.get("revision", 1))
        if request.expected_revision is not None and request.expected_revision != current_revision:
            raise HTTPException(status_code=409, detail="Screenplay draft revision changed; reload before approving")
        if draft.get("status") not in {"pending", "approved", "partially_applied", "applied"}:
            raise HTTPException(status_code=409, detail="Only a pending screenplay draft can be approved")
        draft["status"] = "approved"
        draft["approved_revision"] = current_revision
        draft["approved_at"] = _now()
        draft["updated_at"] = draft["approved_at"]
        _write_drafts(project_dir, drafts)
        result = copy.deepcopy(draft)
    return {"project_id": project_id, "draft": result}


@router.post("/{project_id}/drafts/{draft_id}/reject")
async def reject_screenplay_draft(project_id: str, draft_id: str, request: ScreenplayDraftDecisionRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        draft = next((item for item in drafts if item.get("draft_id") == draft_id), None)
        if draft is None:
            raise HTTPException(status_code=404, detail="Screenplay draft not found")
        current_revision = int(draft.get("revision", 1))
        if request.expected_revision is not None and request.expected_revision != current_revision:
            raise HTTPException(status_code=409, detail="Screenplay draft revision changed; reload before rejecting")
        if draft.get("applications"):
            raise HTTPException(status_code=409, detail="A draft with applied scenes cannot be rejected")
        draft["status"] = "rejected"
        draft["rejected_at"] = _now()
        draft["updated_at"] = draft["rejected_at"]
        _write_drafts(project_dir, drafts)
        result = copy.deepcopy(draft)
    return {"project_id": project_id, "draft": result}


@router.post("/{project_id}/drafts/{draft_id}/apply")
async def apply_screenplay_draft(project_id: str, draft_id: str, request: ScreenplayDraftApplyRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        draft = next((item for item in drafts if item.get("draft_id") == draft_id), None)
        if draft is None:
            raise HTTPException(status_code=404, detail="Screenplay draft not found")
        revision = int(draft.get("revision", 1))
        if request.expected_revision is not None and request.expected_revision != revision:
            raise HTTPException(status_code=409, detail="Screenplay draft revision changed; reload before applying")
        if draft.get("status") not in {"approved", "partially_applied", "applied"}:
            raise HTTPException(status_code=409, detail="Screenplay draft must be approved before applying")
        all_scenes = [scene for scene in draft.get("content", {}).get("scenes", []) if isinstance(scene, dict)]
        available_numbers = {int(scene.get("scene_number", 0)) for scene in all_scenes}
        scene_numbers = request.scene_numbers or sorted(available_numbers)
        if not scene_numbers or any(number not in available_numbers for number in scene_numbers):
            raise HTTPException(status_code=422, detail="Requested scene is not present in the screenplay draft")
        existing_applications = draft.setdefault("applications", [])
        applied: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        now = _now()
        for number in scene_numbers:
            key = _application_key(draft_id, revision, number)
            existing = next((item for item in existing_applications if item.get("application_key") == key and item.get("status") == "applied"), None)
            if existing:
                skipped.append(copy.deepcopy(existing))
                continue
            scene = next(item for item in all_scenes if int(item.get("scene_number", 0)) == number)
            result = await _apply_one_scene(project_id, draft, scene, now)
            application = {
                "application_id": f"application-{uuid.uuid4().hex[:24]}",
                "application_key": key,
                "revision": revision,
                "scene_number": number,
                "scene_id": result["scene_id"],
                "shot_ids": result["shot_ids"],
                "status": "applied",
                "applied_at": now,
            }
            existing_applications.append(application)
            applied.append({**application, "scene": result["scene"]})
        active_numbers = {int(item.get("scene_number")) for item in existing_applications if item.get("revision") == revision and item.get("status") == "applied"}
        draft["status"] = "applied" if active_numbers >= available_numbers else "partially_applied"
        draft["updated_at"] = now
        _write_drafts(project_dir, drafts)
        result_draft = copy.deepcopy(draft)
    return {"project_id": project_id, "draft": result_draft, "applied": applied, "skipped": skipped, "idempotent": not applied and bool(skipped)}


@router.post("/{project_id}/drafts/{draft_id}/applications/{application_id}/undo")
async def undo_screenplay_application(project_id: str, draft_id: str, application_id: str):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        draft = next((item for item in drafts if item.get("draft_id") == draft_id), None)
        if draft is None:
            raise HTTPException(status_code=404, detail="Screenplay draft not found")
        application = next((item for item in draft.get("applications", []) if item.get("application_id") == application_id), None)
        if application is None:
            raise HTTPException(status_code=404, detail="Screenplay application not found")
        if application.get("status") == "undone":
            return {"project_id": project_id, "draft": draft, "application": application, "idempotent": True}
        scene_id = application.get("scene_id")
        scene = next((item for item in routes_scenes._load_scenes(project_id) if item.get("id") == scene_id), None)
        if scene and scene.get("creation_draft_id") != draft_id:
            raise HTTPException(status_code=409, detail="Applied scene no longer belongs to this screenplay draft")
        if scene:
            created_shots = [item for item in routes_shots._load_shots(project_id) if item.get("id") in set(application.get("shot_ids", []))]
            has_media = any(item.get("frame_image_path") or item.get("video_clip_path") or item.get("audio_clip_path") or item.get("video_takes") for item in created_shots)
            if has_media:
                raise HTTPException(status_code=409, detail="Applied scene already has generated media; remove or archive it manually before undo")
            await routes_scenes.delete_scene(project_id, scene_id)
        application["status"] = "undone"
        application["undone_at"] = _now()
        active_numbers = {int(item.get("scene_number")) for item in draft.get("applications", []) if item.get("status") == "applied" and item.get("revision") == draft.get("revision")}
        available_numbers = {int(item.get("scene_number", 0)) for item in draft.get("content", {}).get("scenes", [])}
        draft["status"] = "partially_applied" if active_numbers else "approved"
        if active_numbers >= available_numbers:
            draft["status"] = "applied"
        draft["updated_at"] = _now()
        _write_drafts(project_dir, drafts)
        result = copy.deepcopy(draft)
    return {"project_id": project_id, "draft": result, "application": copy.deepcopy(application), "idempotent": False}


@router.post("/{project_id}/drafts/{draft_id}/scenes/{scene_number}/regenerate")
async def regenerate_screenplay_scene(project_id: str, draft_id: str, scene_number: int, request: ScreenplaySceneRegenerateRequest):
    project_dir = _project_dir(project_id)
    draft = _find_draft(project_dir, draft_id)
    if scene_number < 1:
        raise HTTPException(status_code=400, detail="Invalid scene number")
    current_scene = next((scene for scene in draft.get("content", {}).get("scenes", []) if scene.get("scene_number") == scene_number), None)
    if current_scene is None:
        raise HTTPException(status_code=404, detail="Screenplay draft scene not found")
    session = _find_session(project_dir, str(draft.get("session_id")))
    source_id = request.source_id or draft.get("source_id") or session.get("source_id")
    chapter_id = request.chapter_id if request.chapter_id is not None else draft.get("chapter_id") or session.get("chapter_id")
    context, context_meta = _load_context(project_dir, source_id, chapter_id, request.context_chars)
    if not context:
        raise HTTPException(status_code=422, detail={"code": "creation_source_required", "message": "重新生成场景前请先选择原文或章节"})
    continuity = json.dumps(current_scene, ensure_ascii=False)
    prompt = f"{request.instruction.strip()}\n\n当前场景草稿如下，请在其基础上重写并只返回一个场景：\n{continuity[:12000]}"
    messages = _screenplay_draft_messages(session, prompt, context, context_meta, 1, request.shots_per_scene)
    base_revision = int(draft.get("revision", 1))
    try:
        reply = chat_completion(
            messages,
            session_id=str(draft.get("session_id")),
            provider_conversation_id=session.get("provider_conversation_id"),
        )
        payload = _extract_json_object(reply.content)
        replacement = _normalize_screenplay_draft(payload, source_id, chapter_id, 1, request.shots_per_scene)["scenes"][0]
        replacement["scene_number"] = scene_number
    except CreationLLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc

    now = _now()
    async with _vault_write_lock():
        drafts = _read_drafts(project_dir)
        stored = next((item for item in drafts if item.get("draft_id") == draft_id), None)
        if stored is None:
            raise HTTPException(status_code=404, detail="Screenplay draft not found")
        if int(stored.get("revision", 1)) != base_revision:
            raise HTTPException(status_code=409, detail="Screenplay draft changed; reload before regenerating")
        old_content = copy.deepcopy(stored["content"])
        new_content = copy.deepcopy(stored["content"])
        new_content["scenes"] = [replacement if scene.get("scene_number") == scene_number else scene for scene in new_content.get("scenes", [])]
        next_revision = base_revision + 1
        stored["content"] = new_content
        stored["revision"] = next_revision
        stored["revisions"] = [*stored.get("revisions", []), {"revision": next_revision, "reason": f"regenerate_scene:{scene_number}", "created_at": now, "content": new_content}]
        stored["provider"] = reply.provider
        stored["model"] = reply.model
        stored["usage"] = reply.usage
        stored["status"] = "pending"
        stored["updated_at"] = now
        _write_drafts(project_dir, drafts)
        result = copy.deepcopy(stored)
    return {"project_id": project_id, "draft": result, "previous_scene": old_content["scenes"][scene_number - 1] if len(old_content.get("scenes", [])) >= scene_number else None}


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
