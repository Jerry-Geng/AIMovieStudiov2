"""Project-scoped AI director sessions.

The director is deliberately an advisory layer. It can persist conversations
and propose structured cards, but it has no code path that writes scenes,
assets, shots, timelines, queues, or generation jobs.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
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

from core.schemas.scene import SceneLighting, SceneMood, SceneTimeOfDay
from core.schemas.shot import ShotType


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_SESSION_LOCKS: dict[str, asyncio.Lock] = {}

DirectorScope = Literal["project", "screenplay", "scene", "shot"]
DirectorCardKind = Literal["brief", "character", "scene", "shot", "prompt", "question", "checklist"]
DirectorCardStatus = Literal["proposed", "accepted", "rejected", "superseded"]
CreativeBlockKind = Literal["theme", "characters", "world", "scene_outline", "screenplay"]
CreativeBlockStatus = Literal["proposed", "accepted", "rejected"]
ScreenplayPlanStatus = Literal["draft", "applied"]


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
    creative_plans: List["CreativePlan"] = Field(default_factory=list, max_length=50)
    screenplay_plans: List["ScreenplayPlan"] = Field(default_factory=list, max_length=50)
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


class CreativeRevision(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    content: Any = Field(default_factory=dict)
    created_at: str = ""


class CreativeBlock(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: CreativeBlockKind
    title: str = Field(min_length=1, max_length=256)
    status: CreativeBlockStatus = "proposed"
    content: Any = Field(default_factory=dict)
    revisions: List[CreativeRevision] = Field(default_factory=list, max_length=50)
    current_revision_id: str = Field(min_length=1, max_length=128)
    created_at: str = ""
    updated_at: str = ""


class CreativePlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    idea: str = Field(min_length=1, max_length=20_000)
    blocks: List[CreativeBlock] = Field(default_factory=list, max_length=5)
    created_at: str = ""
    updated_at: str = ""


class CreativePlanRequest(BaseModel):
    idea: str = Field(min_length=1, max_length=20_000)


class CreativeRewriteRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=4_000)


class CreativeBlockDecision(BaseModel):
    status: Literal["accepted", "rejected"]


class CreativeRollbackRequest(BaseModel):
    revision_id: str | None = Field(default=None, min_length=1, max_length=128)


class CreativePlanDraft(BaseModel):
    theme: Dict[str, Any] = Field(default_factory=dict)
    characters: List[Dict[str, Any]] = Field(default_factory=list)
    world: Dict[str, Any] = Field(default_factory=dict)
    scene_outline: List[Dict[str, Any]] = Field(default_factory=list)
    screenplay: Dict[str, Any] = Field(default_factory=dict)


class ScreenplayShotPlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    scene_index: int = Field(ge=0)
    shot_type: str = Field(default="medium", min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=20_000)
    action: str = Field(default="", max_length=20_000)
    action_lines: List[str] = Field(default_factory=list, max_length=256)
    dialogue: str = Field(default="", max_length=20_000)
    dialogue_blocks: List[Dict[str, Any]] = Field(default_factory=list, max_length=256)
    transition: str | None = Field(default=None, max_length=256)
    visual_direction: str = Field(default="", max_length=20_000)
    camera_movement: Dict[str, Any] | None = None
    duration_seconds: float | None = Field(default=None, ge=1.0, le=30.0)
    character_asset_ids: List[str] = Field(default_factory=list, max_length=128)
    prop_asset_ids: List[str] = Field(default_factory=list, max_length=128)


class ScreenplayScenePlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    scene_index: int = Field(ge=0)
    scene_number: int = Field(ge=1)
    heading: str = Field(default="", max_length=512)
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=20_000)
    screenplay_location: str = Field(default="", max_length=512)
    time_of_day: str = Field(default="day", max_length=64)
    mood: str = Field(default="neutral", max_length=64)
    lighting: str = Field(default="natural", max_length=64)
    shots: List[ScreenplayShotPlan] = Field(default_factory=list, max_length=100)


class ScreenplayPlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    creative_plan_id: str = Field(min_length=1, max_length=128)
    status: ScreenplayPlanStatus = "draft"
    scenes: List[ScreenplayScenePlan] = Field(default_factory=list, max_length=100)
    applied_scene_ids: List[str] = Field(default_factory=list, max_length=100)
    applied_shot_ids: List[str] = Field(default_factory=list, max_length=10_000)
    created_at: str = ""
    updated_at: str = ""


class ScreenplayPlanUpdateRequest(BaseModel):
    scenes: List[ScreenplayScenePlan] = Field(max_length=100)


class ScreenplayPlanApplyRequest(BaseModel):
    confirm: bool = False


class ScreenplayPlanApplyResponse(BaseModel):
    session: DirectorSession
    scenes_created: int
    shots_created: int
    scene_ids: List[str]
    shot_ids: List[str]


DirectorSession.model_rebuild()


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


def _find_creative_plan(session: DirectorSession, plan_id: str) -> CreativePlan:
    plan = next((item for item in session.creative_plans if item.id == plan_id), None)
    if plan is None:
        raise HTTPException(status_code=404, detail="Creative plan not found")
    return plan


def _find_creative_block(plan: CreativePlan, block_id: str) -> CreativeBlock:
    block = next((item for item in plan.blocks if item.id == block_id), None)
    if block is None:
        raise HTTPException(status_code=404, detail="Creative block not found")
    return block


def _find_screenplay_plan(session: DirectorSession, plan_id: str) -> ScreenplayPlan:
    plan = next((item for item in session.screenplay_plans if item.id == plan_id), None)
    if plan is None:
        raise HTTPException(status_code=404, detail="Screenplay plan not found")
    return plan


def _fallback_creative_plan(idea: str) -> CreativePlanDraft:
    normalized = idea.strip()
    return CreativePlanDraft(
        theme={
            "logline": normalized,
            "core_conflict": "待补充：主角想要什么，以及什么力量阻止了他/她？",
            "tone": "待定",
            "themes": [],
        },
        characters=[{
            "name": "主角",
            "role": "protagonist",
            "traits": [],
            "goal": "待定",
            "arc": "从被动寻找答案到主动承担选择",
        }],
        world={
            "setting": "待定",
            "rules": [],
            "conflicts": [],
            "visual_style": "待定",
        },
        scene_outline=[{
            "index": 1,
            "title": "开场",
            "purpose": "建立人物与核心冲突",
            "beats": [normalized],
            "duration_hint": "待定",
        }],
        screenplay={
            "format": "draft",
            "scenes": [{
                "scene_number": 1,
                "heading": "待定",
                "action": normalized,
                "dialogue": [],
            }],
            "text": normalized,
        },
    )


def _fallback_creative_rewrite(block: CreativeBlock, instruction: str) -> Any:
    current = deepcopy(block.content)
    if isinstance(current, dict):
        return {**current, "revision_note": instruction, "rewrite_request": instruction}
    if isinstance(current, list):
        return {"items": current, "revision_note": instruction, "rewrite_request": instruction}
    return {"previous": current, "revision_note": instruction, "rewrite_request": instruction}


def _build_creative_plan(idea: str, draft: CreativePlanDraft) -> CreativePlan:
    now = _utc_now()
    plan_id = f"creative-plan-{uuid.uuid4().hex}"
    blocks: list[CreativeBlock] = []
    for kind, title, content in (
        ("theme", "主题", draft.theme),
        ("characters", "人物", draft.characters),
        ("world", "世界观", draft.world),
        ("scene_outline", "场景大纲", draft.scene_outline),
        ("screenplay", "剧本草稿", draft.screenplay),
    ):
        revision_id = f"creative-revision-{uuid.uuid4().hex}"
        blocks.append(CreativeBlock(
            id=f"creative-block-{uuid.uuid4().hex}",
            kind=kind,
            title=title,
            content=content,
            revisions=[CreativeRevision(id=revision_id, content=deepcopy(content), created_at=now)],
            current_revision_id=revision_id,
            created_at=now,
            updated_at=now,
        ))
    return CreativePlan(id=plan_id, idea=idea.strip(), blocks=blocks, created_at=now, updated_at=now)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(part for part in (_text(item) for item in value) if part).strip()
    if isinstance(value, dict):
        for key in ("text", "content", "description", "action"):
            if key in value and _text(value[key]):
                return _text(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in (_text(item) for item in value) if item.strip()]


def _dialogue_details(value: Any) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(value, list):
        return _text(value), []
    blocks: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            block = {
                "character": _text(item.get("character")),
                "parenthetical": _text(item.get("parenthetical")) or None,
                "text": _text(item.get("text") or item.get("dialogue")),
            }
            if block["character"] or block["text"]:
                blocks.append(block)
        elif _text(item):
            blocks.append({"character": "", "parenthetical": None, "text": _text(item)})
    dialogue = "\n\n".join(
        "\n".join(part for part in (
            block.get("character", ""),
            f"({block['parenthetical']})" if block.get("parenthetical") else "",
            block.get("text", ""),
        ) if part)
        for block in blocks
    )
    return dialogue, blocks


def _screenplay_shot_plan(raw: Any, scene_index: int, shot_index: int, scene_action: str = "") -> ScreenplayShotPlan:
    item = raw if isinstance(raw, dict) else {"action": _text(raw)}
    action = _text(item.get("action") or item.get("description") or scene_action)
    dialogue_value = item.get("dialogue_blocks") if isinstance(item.get("dialogue_blocks"), list) else item.get("dialogue")
    dialogue, dialogue_blocks = _dialogue_details(dialogue_value)
    if isinstance(item.get("dialogue_blocks"), list):
        dialogue_blocks = [dict(block) for block in item["dialogue_blocks"] if isinstance(block, dict)]
    name = _text(item.get("name") or item.get("heading")) or f"镜头 {shot_index + 1}"
    description = _text(item.get("description")) or "\n\n".join(part for part in (action, dialogue) if part) or name
    raw_duration = item.get("duration_seconds")
    duration = raw_duration if isinstance(raw_duration, (int, float)) and not isinstance(raw_duration, bool) and 1 <= raw_duration <= 30 else None
    raw_camera = item.get("camera_movement")
    camera_movement = dict(raw_camera) if isinstance(raw_camera, dict) else None
    action_lines = item.get("action_lines") if isinstance(item.get("action_lines"), list) else ([action] if action else [])
    shot_type = _text(item.get("shot_type")) or "medium"
    return ScreenplayShotPlan(
        id=f"screenplay-shot-{uuid.uuid4().hex}",
        scene_index=scene_index,
        shot_type=shot_type,
        name=name,
        description=description,
        action=action,
        action_lines=[_text(line) for line in action_lines if _text(line)],
        dialogue=dialogue,
        dialogue_blocks=dialogue_blocks,
        transition=_text(item.get("transition")) or None,
        visual_direction=_text(item.get("visual_direction")),
        camera_movement=camera_movement,
        duration_seconds=duration,
        character_asset_ids=_string_list(item.get("character_asset_ids")),
        prop_asset_ids=_string_list(item.get("prop_asset_ids")),
    )


def _screenplay_to_plan(creative_plan: CreativePlan) -> ScreenplayPlan:
    screenplay_block = next((block for block in creative_plan.blocks if block.kind == "screenplay"), None)
    if screenplay_block is None:
        raise HTTPException(status_code=400, detail="Creative plan has no screenplay block")
    screenplay = screenplay_block.content if isinstance(screenplay_block.content, dict) else {}
    raw_scenes = screenplay.get("scenes") if isinstance(screenplay.get("scenes"), list) else []
    if not raw_scenes:
        outline_block = next((block for block in creative_plan.blocks if block.kind == "scene_outline"), None)
        outline = outline_block.content if outline_block is not None else []
        raw_scenes = outline.get("items") if isinstance(outline, dict) and isinstance(outline.get("items"), list) else outline
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raw_scenes = [{"heading": "未命名场景", "action": _text(screenplay.get("text"))}]

    scenes: list[ScreenplayScenePlan] = []
    for scene_index, raw in enumerate(raw_scenes):
        item = raw if isinstance(raw, dict) else {"action": _text(raw)}
        heading = _text(item.get("heading") or item.get("slugline") or item.get("scene_heading"))
        location = _text(item.get("screenplay_location") or item.get("location"))
        name = _text(item.get("name") or location or heading) or f"场景 {scene_index + 1}"
        scene_action = _text(item.get("action") or item.get("description"))
        raw_shots = item.get("shots") if isinstance(item.get("shots"), list) else [item]
        shots = [
            _screenplay_shot_plan(shot, scene_index, shot_index, scene_action)
            for shot_index, shot in enumerate(raw_shots)
        ]
        if not shots:
            shots = [_screenplay_shot_plan(item, scene_index, 0, scene_action)]
        raw_scene_number = item.get("scene_number")
        scene_number = raw_scene_number if isinstance(raw_scene_number, int) and raw_scene_number > 0 else scene_index + 1
        scenes.append(ScreenplayScenePlan(
            id=f"screenplay-scene-{uuid.uuid4().hex}",
            scene_index=scene_index,
            scene_number=scene_number,
            heading=heading,
            name=name,
            description=_text(item.get("description") or scene_action),
            screenplay_location=location,
            time_of_day=_text(item.get("time_of_day")) or "day",
            mood=_text(item.get("mood")) or "neutral",
            lighting=_text(item.get("lighting")) or "natural",
            shots=shots,
        ))
    now = _utc_now()
    return ScreenplayPlan(
        id=f"screenplay-plan-{uuid.uuid4().hex}",
        creative_plan_id=creative_plan.id,
        scenes=scenes,
        created_at=now,
        updated_at=now,
    )


def _load_project_list(project_id: str, filename: str) -> list[dict[str, Any]]:
    path = _project_dir(project_id) / filename
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Project index must contain a list")
        return [item for item in raw if isinstance(item, dict)]
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Project {filename} is invalid") from exc


def _save_project_list(project_id: str, filename: str, records: list[dict[str, Any]]) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / filename
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=f".{destination.stem}-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(records, temporary_file, ensure_ascii=False, indent=2, default=str)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Could not save project {filename}") from exc


def _safe_enum(value: str, enum_type: Any, default: str) -> str:
    values = {item.value for item in enum_type}
    return value if value in values else default


def _screenplay_breakdown_item(shot: ScreenplayShotPlan) -> dict[str, Any]:
    return shot.model_dump(mode="json", exclude={"id"})


def _apply_screenplay_plan(project_id: str, plan: ScreenplayPlan) -> tuple[list[str], list[str]]:
    scenes = _load_project_list(project_id, "scenes.json")
    shots = _load_project_list(project_id, "shots.json")
    scene_ids: list[str] = []
    shot_ids: list[str] = []
    scene_order = len(scenes)
    shot_order = len(shots)
    for scene_plan in plan.scenes:
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        scene_id = str(uuid.uuid4())
        scene_shots: list[dict[str, Any]] = []
        scene_shot_ids: list[str] = []
        for shot_index, shot_plan in enumerate(scene_plan.shots):
            shot_id = str(uuid.uuid4())
            scene_shot_ids.append(shot_id)
            shot_ids.append(shot_id)
            scene_shots.append(_screenplay_breakdown_item(shot_plan))
            shots.append({
                "id": shot_id,
                "project_id": project_id,
                "scene_id": scene_id,
                "name": shot_plan.name,
                "shot_type": _safe_enum(shot_plan.shot_type, ShotType, ShotType.MEDIUM.value),
                "status": "draft",
                "description": shot_plan.description,
                "notes": None,
                "script_breakdown_index": shot_index,
                "hidden": False,
                "sequence_order": shot_order,
                "assets": [],
                "scene_asset_ids": [],
                "shot_asset_ids": [],
                "excluded_scene_asset_ids": [],
                "screenplay_assets": [],
                "excluded_screenplay_asset_ids": [],
                "frame_image_path": None,
                "angle_images": {},
                "video_clip_path": None,
                "video_takes": [],
                "audio_clip_path": None,
                "last_frame_path": None,
                "camera_params": None,
                "camera_movement": shot_plan.camera_movement,
                "planned_video_duration_seconds": shot_plan.duration_seconds,
                "generation_recipe": None,
                "created_at": now,
                "updated_at": now,
            })
            shot_order += 1
        scene_ids.append(scene_id)
        scenes.append({
            "id": scene_id,
            "project_id": project_id,
            "name": scene_plan.name,
            "description": scene_plan.description,
            "screenplay_location": scene_plan.screenplay_location,
            "sequence_order": scene_order,
            "time_of_day": _safe_enum(scene_plan.time_of_day, SceneTimeOfDay, SceneTimeOfDay.DAY.value),
            "mood": _safe_enum(scene_plan.mood, SceneMood, SceneMood.NEUTRAL.value),
            "lighting": _safe_enum(scene_plan.lighting, SceneLighting, SceneLighting.NATURAL.value),
            "defaults": {
                "aspect_ratio": "16:9",
                "composition_preset": None,
                "lighting_mood": None,
                "hero_cast_id": None,
                "location_id": None,
                "prop_id": None,
            },
            "reference_assets": [],
            "establishing_frame_path": None,
            "shot_ids": scene_shot_ids,
            "script_breakdown": scene_shots,
            "created_at": now,
            "updated_at": now,
        })
        scene_order += 1
    _save_project_list(project_id, "scenes.json", scenes)
    _save_project_list(project_id, "shots.json", shots)
    return scene_ids, shot_ids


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


async def _generate_creative_plan(session: DirectorSession, idea: str) -> CreativePlanDraft:
    """Generate an isolated five-part creative draft, never a project mutation."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return _fallback_creative_plan(idea)

    system = (
        "You are a screenwriting planner. Return JSON only with exactly these keys: "
        "theme(object), characters(array of objects), world(object), "
        "scene_outline(array of objects), screenplay(object). "
        "Create a useful but explicitly editable draft from the one-line idea. "
        "Do not claim to have changed a project, created assets, or started a job. "
        f"Current director context: {session.context.model_dump_json()}"
    )
    payload = {
        "model": os.getenv("DIRECTOR_MODEL", "gpt-4o-mini"),
        "temperature": 0.7,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": idea.strip()}],
    }
    endpoint = os.getenv("DIRECTOR_OPENAI_URL", "https://api.openai.com/v1/chat/completions")
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(endpoint, headers={"Authorization": f"Bearer {api_key}"}, json=payload)
            response.raise_for_status()
            result = response.json()
            raw_content = result["choices"][0]["message"]["content"]
            if not isinstance(raw_content, str):
                raise ValueError("Creative plan model returned a non-text response")
            return CreativePlanDraft.model_validate(json.loads(raw_content))
    except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return _fallback_creative_plan(idea)


async def _generate_creative_rewrite(session: DirectorSession, block: CreativeBlock, instruction: str) -> Any:
    """Rewrite one block in memory; the caller owns persistence and revision creation."""
    fallback = _fallback_creative_rewrite(block, instruction)
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return fallback

    system = (
        "You are revising one block of a screenplay planning draft. Return JSON only as "
        "{content: any JSON value}. Preserve useful information unless the instruction asks "
        "for a change. Never mutate a project or claim to have applied the result. "
        f"Block kind: {block.kind}. Director context: {session.context.model_dump_json()}"
    )
    payload = {
        "model": os.getenv("DIRECTOR_MODEL", "gpt-4o-mini"),
        "temperature": 0.7,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps({"current": block.content, "instruction": instruction}, ensure_ascii=False)},
        ],
    }
    endpoint = os.getenv("DIRECTOR_OPENAI_URL", "https://api.openai.com/v1/chat/completions")
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(endpoint, headers={"Authorization": f"Bearer {api_key}"}, json=payload)
            response.raise_for_status()
            result = response.json()
            raw_content = result["choices"][0]["message"]["content"]
            if not isinstance(raw_content, str):
                raise ValueError("Creative rewrite model returned a non-text response")
            decoded = json.loads(raw_content)
            if not isinstance(decoded, dict) or "content" not in decoded:
                raise ValueError("Creative rewrite model returned an invalid shape")
            return decoded["content"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return fallback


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


@router.post("/{project_id}/sessions/{session_id}/creative-plans", response_model=DirectorSession, status_code=201)
async def create_creative_plan(project_id: str, session_id: str, request: CreativePlanRequest):
    idea = request.idea.strip()
    if not idea:
        raise HTTPException(status_code=422, detail="Creative idea must not be empty")
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.creative_plans) >= 50:
            raise HTTPException(status_code=409, detail="Creative plan limit reached")
        session_snapshot = session.model_copy(deep=True)

    draft = await _generate_creative_plan(session_snapshot, idea)
    plan = _build_creative_plan(idea, draft)
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.creative_plans) >= 50:
            raise HTTPException(status_code=409, detail="Creative plan limit reached")
        session.creative_plans.append(plan)
        session.updated_at = plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/creative-plans/{creative_plan_id}/screenplay-plans",
    response_model=DirectorSession,
    status_code=201,
)
async def create_screenplay_plan(project_id: str, session_id: str, creative_plan_id: str):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.screenplay_plans) >= 50:
            raise HTTPException(status_code=409, detail="Screenplay plan limit reached")
        creative_plan = _find_creative_plan(session, creative_plan_id)
        screenplay_plan = _screenplay_to_plan(creative_plan)
        session.screenplay_plans.append(screenplay_plan)
        session.updated_at = screenplay_plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.put(
    "/{project_id}/sessions/{session_id}/screenplay-plans/{screenplay_plan_id}",
    response_model=DirectorSession,
)
async def update_screenplay_plan(
    project_id: str,
    session_id: str,
    screenplay_plan_id: str,
    request: ScreenplayPlanUpdateRequest,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_screenplay_plan(session, screenplay_plan_id)
        if plan.status != "draft":
            raise HTTPException(status_code=409, detail="Applied screenplay plans cannot be edited")
        plan.scenes = request.scenes
        plan.updated_at = _utc_now()
        session.updated_at = plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/screenplay-plans/{screenplay_plan_id}/apply",
    response_model=ScreenplayPlanApplyResponse,
)
async def apply_screenplay_plan(
    project_id: str,
    session_id: str,
    screenplay_plan_id: str,
    request: ScreenplayPlanApplyRequest,
):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required before applying the screenplay plan")
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_screenplay_plan(session, screenplay_plan_id)
        if plan.status != "draft":
            raise HTTPException(status_code=409, detail="Screenplay plan has already been applied")
        if not plan.scenes:
            raise HTTPException(status_code=400, detail="Screenplay plan has no scenes")
        scene_ids, shot_ids = _apply_screenplay_plan(project_id, plan)
        now = _utc_now()
        plan.status = "applied"
        plan.applied_scene_ids = scene_ids
        plan.applied_shot_ids = shot_ids
        plan.updated_at = now
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return ScreenplayPlanApplyResponse(
            session=session,
            scenes_created=len(scene_ids),
            shots_created=len(shot_ids),
            scene_ids=scene_ids,
            shot_ids=shot_ids,
        )


@router.post(
    "/{project_id}/sessions/{session_id}/creative-plans/{plan_id}/blocks/{block_id}/decision",
    response_model=DirectorSession,
)
async def decide_creative_block(
    project_id: str,
    session_id: str,
    plan_id: str,
    block_id: str,
    request: CreativeBlockDecision,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_creative_plan(session, plan_id)
        block = _find_creative_block(plan, block_id)
        if block.status != "proposed":
            raise HTTPException(status_code=409, detail="Only proposed creative blocks can be decided")
        block.status = request.status
        block.updated_at = _utc_now()
        plan.updated_at = block.updated_at
        session.updated_at = block.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/creative-plans/{plan_id}/blocks/{block_id}/rewrite",
    response_model=DirectorSession,
)
async def rewrite_creative_block(
    project_id: str,
    session_id: str,
    plan_id: str,
    block_id: str,
    request: CreativeRewriteRequest,
):
    instruction = request.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=422, detail="Rewrite instruction must not be empty")
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_creative_plan(session, plan_id)
        block = _find_creative_block(plan, block_id)
        session_snapshot = session.model_copy(deep=True)
        block_snapshot = block.model_copy(deep=True)

    new_content = await _generate_creative_rewrite(session_snapshot, block_snapshot, instruction)
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_creative_plan(session, plan_id)
        block = _find_creative_block(plan, block_id)
        if len(block.revisions) >= 50:
            raise HTTPException(status_code=409, detail="Creative block revision limit reached")
        now = _utc_now()
        revision = CreativeRevision(
            id=f"creative-revision-{uuid.uuid4().hex}",
            content=deepcopy(new_content),
            created_at=now,
        )
        block.revisions.append(revision)
        block.content = deepcopy(new_content)
        block.current_revision_id = revision.id
        block.status = "proposed"
        block.updated_at = now
        plan.updated_at = now
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/creative-plans/{plan_id}/blocks/{block_id}/rollback",
    response_model=DirectorSession,
)
async def rollback_creative_block(
    project_id: str,
    session_id: str,
    plan_id: str,
    block_id: str,
    request: CreativeRollbackRequest | None = None,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_creative_plan(session, plan_id)
        block = _find_creative_block(plan, block_id)
        if len(block.revisions) < 2:
            raise HTTPException(status_code=409, detail="Creative block has no previous revision")
        target_id = request.revision_id if request is not None and request.revision_id else None
        if target_id:
            target = next((item for item in block.revisions if item.id == target_id), None)
            if target is None:
                raise HTTPException(status_code=404, detail="Creative revision not found")
            if target.id == block.current_revision_id:
                raise HTTPException(status_code=409, detail="Creative block is already on that revision")
        else:
            current_index = next(
                (index for index, item in enumerate(block.revisions) if item.id == block.current_revision_id),
                len(block.revisions) - 1,
            )
            if current_index <= 0:
                raise HTTPException(status_code=409, detail="Creative block has no previous revision")
            target = block.revisions[current_index - 1]
        now = _utc_now()
        block.content = deepcopy(target.content)
        block.current_revision_id = target.id
        block.status = "proposed"
        block.updated_at = now
        plan.updated_at = now
        session.updated_at = now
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
