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
import re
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
AssetEntityKind = Literal["character", "location", "prop", "wardrobe", "style"]
AssetMatchType = Literal["exact", "candidate", "new"]
AssetDecision = Literal["pending", "accepted", "rejected"]
ChangeEntityType = Literal["scene", "shot", "asset", "timeline"]
ChangeStatus = Literal["pending", "accepted", "rejected", "applied"]
ChangeSetStatus = Literal["draft", "partially_applied", "applied", "undone"]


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
    asset_plans: List["AssetPlan"] = Field(default_factory=list, max_length=50)
    prompt_plans: List["PromptPlan"] = Field(default_factory=list, max_length=50)
    change_sets: List["ChangeSet"] = Field(default_factory=list, max_length=100)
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


class AssetMatchCandidate(BaseModel):
    asset_id: str = Field(min_length=1, max_length=128)
    asset_type: str = Field(min_length=1, max_length=64)
    asset_name: str = Field(min_length=1, max_length=256)
    score: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1, max_length=2_000)
    conflicts: List[str] = Field(default_factory=list, max_length=32)


class AssetPlanItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: AssetEntityKind
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=20_000)
    source_refs: List[str] = Field(default_factory=list, max_length=256)
    match_type: AssetMatchType
    candidates: List[AssetMatchCandidate] = Field(default_factory=list, max_length=10)
    proposed_asset: Dict[str, Any] = Field(default_factory=dict)
    reasons: List[str] = Field(default_factory=list, max_length=32)
    conflicts: List[str] = Field(default_factory=list, max_length=32)
    needs_confirmation: bool = True
    decision: AssetDecision = "pending"


class AssetPlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    screenplay_plan_id: str = Field(min_length=1, max_length=128)
    items: List[AssetPlanItem] = Field(default_factory=list, max_length=1_000)
    created_at: str = ""
    updated_at: str = ""


class PromptReference(BaseModel):
    asset_id: str = Field(min_length=1, max_length=128)
    asset_type: str = Field(min_length=1, max_length=64)
    asset_name: str = Field(min_length=1, max_length=256)
    role: str = Field(min_length=1, max_length=128)
    image_path: str | None = None
    reason: str = Field(default="", max_length=2_000)
    order: int = Field(ge=0)


class PromptPlanEntry(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    scene_plan_id: str = Field(min_length=1, max_length=128)
    shot_plan_id: str = Field(min_length=1, max_length=128)
    scene_number: int = Field(ge=1)
    shot_name: str = Field(min_length=1, max_length=256)
    positive_prompt: str = Field(default="", max_length=20_000)
    negative_prompt: str = Field(default="", max_length=20_000)
    reference_order: List[PromptReference] = Field(default_factory=list, max_length=128)
    model_id: str = Field(min_length=1, max_length=256)
    model_capabilities: Dict[str, Any] = Field(default_factory=dict)
    driver_request: Dict[str, Any] = Field(default_factory=dict)


class PromptPlan(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    screenplay_plan_id: str = Field(min_length=1, max_length=128)
    model_id: str = Field(min_length=1, max_length=256)
    model_capabilities: Dict[str, Any] = Field(default_factory=dict)
    entries: List[PromptPlanEntry] = Field(default_factory=list, max_length=10_000)
    created_at: str = ""
    updated_at: str = ""


class PromptPlanRequest(BaseModel):
    model_id: str = Field(default="qwen_image", min_length=1, max_length=256)
    model_capabilities: Dict[str, Any] = Field(default_factory=dict)
    negative_prompt: str = Field(
        default="low quality, blurry, deformed, extra limbs, inconsistent identity, watermark, text",
        max_length=20_000,
    )


class PromptPlanUpdateRequest(BaseModel):
    entries: List[PromptPlanEntry] = Field(max_length=10_000)


class ChangeOperation(BaseModel):
    id: str = Field(default="", max_length=128)
    entity_type: ChangeEntityType
    entity_id: str = Field(min_length=1, max_length=128)
    field_path: str = Field(min_length=1, max_length=512)
    before: Any = None
    after: Any = None
    reason: str = Field(default="", max_length=4_000)
    status: ChangeStatus = "pending"
    updated_at: str = ""


class ChangeSet(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=256)
    source: str = Field(default="agent", max_length=128)
    changes: List[ChangeOperation] = Field(default_factory=list, max_length=500)
    status: ChangeSetStatus = "draft"
    created_at: str = ""
    updated_at: str = ""


class ChangeSetCreateRequest(BaseModel):
    title: str = Field(default="导演变更建议", max_length=256)
    source: str = Field(default="agent", max_length=128)
    changes: List[ChangeOperation] = Field(min_length=1, max_length=500)


class ChangeSetDecision(BaseModel):
    status: Literal["accepted", "rejected"]


class ChangeSetApplyRequest(BaseModel):
    confirm: bool = False
    change_ids: List[str] | None = Field(default=None, max_length=500)


class ChangeSetMutationResponse(BaseModel):
    session: DirectorSession
    changed_ids: List[str]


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


def _find_asset_plan(session: DirectorSession, plan_id: str) -> AssetPlan:
    plan = next((item for item in session.asset_plans if item.id == plan_id), None)
    if plan is None:
        raise HTTPException(status_code=404, detail="Asset plan not found")
    return plan


def _find_prompt_plan(session: DirectorSession, plan_id: str) -> PromptPlan:
    plan = next((item for item in session.prompt_plans if item.id == plan_id), None)
    if plan is None:
        raise HTTPException(status_code=404, detail="Prompt plan not found")
    return plan


def _find_change_set(session: DirectorSession, change_set_id: str) -> ChangeSet:
    change_set = next((item for item in session.change_sets if item.id == change_set_id), None)
    if change_set is None:
        raise HTTPException(status_code=404, detail="Change set not found")
    return change_set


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


def _asset_name_key(value: Any) -> str:
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", " ", _text(value).casefold())
    return " ".join(normalized.split())


def _is_placeholder(value: Any) -> bool:
    return _asset_name_key(value) in {"", "待定", "未知", "unknown", "tbd", "n a"}


def _asset_kind_types(kind: str) -> set[str]:
    return {
        "character": {"character"},
        "location": {"location"},
        "prop": {"prop", "vehicle"},
        "wardrobe": {"character", "prop", "style"},
        "style": {"style", "effect"},
    }.get(kind, set())


def _asset_plan_mentions(
    creative_plan: CreativePlan,
    screenplay_plan: ScreenplayPlan,
    assets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_id = {asset.get("id"): asset for asset in assets if asset.get("id")}
    mentions: dict[tuple[str, str], dict[str, Any]] = {}

    def add(kind: str, name: Any, description: Any, source_ref: str, explicit_asset_id: str | None = None) -> None:
        normalized_name = _text(name)
        if _is_placeholder(normalized_name):
            if explicit_asset_id and explicit_asset_id in by_id:
                normalized_name = _text(by_id[explicit_asset_id].get("name"))
            if _is_placeholder(normalized_name):
                return
        key = (kind, _asset_name_key(normalized_name))
        item = mentions.setdefault(key, {
            "kind": kind,
            "name": normalized_name,
            "description": _text(description),
            "source_refs": [],
            "explicit_asset_ids": [],
        })
        if source_ref and source_ref not in item["source_refs"]:
            item["source_refs"].append(source_ref)
        if explicit_asset_id and explicit_asset_id not in item["explicit_asset_ids"]:
            item["explicit_asset_ids"].append(explicit_asset_id)
        if not item["description"] and _text(description):
            item["description"] = _text(description)

    characters_block = next((block for block in creative_plan.blocks if block.kind == "characters"), None)
    if characters_block and isinstance(characters_block.content, list):
        for character in characters_block.content:
            if not isinstance(character, dict):
                continue
            name = character.get("name") or character.get("character")
            add("character", name, character.get("description") or character.get("traits"), f"creative:{characters_block.id}", character.get("asset_id"))
            wardrobe = character.get("wardrobe") or character.get("costume") or character.get("clothing")
            if isinstance(wardrobe, list):
                for item in wardrobe:
                    add("wardrobe", item.get("name") if isinstance(item, dict) else item, item.get("description") if isinstance(item, dict) else "", f"creative:{characters_block.id}")
            else:
                add("wardrobe", wardrobe, f"{_text(name)} 的服装", f"creative:{characters_block.id}")

    world_block = next((block for block in creative_plan.blocks if block.kind == "world"), None)
    if world_block and isinstance(world_block.content, dict):
        world = world_block.content
        add("location", world.get("setting"), world.get("setting_description"), f"creative:{world_block.id}")
        for field, kind in (("locations", "location"), ("props", "prop"), ("wardrobe", "wardrobe"), ("costumes", "wardrobe"), ("styles", "style")):
            values = world.get(field)
            if not isinstance(values, list):
                values = [values] if values is not None else []
            for value in values:
                add(kind, value.get("name") if isinstance(value, dict) else value, value.get("description") if isinstance(value, dict) else "", f"creative:{world_block.id}")
        add("style", world.get("visual_style") or world.get("style"), "世界观视觉风格", f"creative:{world_block.id}")

    for scene in screenplay_plan.scenes:
        scene_ref = f"screenplay:{screenplay_plan.id}:scene:{scene.id}"
        add("location", scene.screenplay_location or scene.name, scene.description, scene_ref)
        for shot in scene.shots:
            shot_ref = f"{scene_ref}:shot:{shot.id}"
            for line in shot.dialogue_blocks:
                if isinstance(line, dict):
                    add("character", line.get("character"), "对白角色", shot_ref)
            for asset_id in shot.character_asset_ids:
                asset = by_id.get(asset_id)
                add("character", asset.get("name") if asset else asset_id, asset.get("description") if asset else "镜头计划显式引用", shot_ref, asset_id)
            for asset_id in shot.prop_asset_ids:
                asset = by_id.get(asset_id)
                add("prop", asset.get("name") if asset else asset_id, asset.get("description") if asset else "镜头计划显式引用", shot_ref, asset_id)
    return list(mentions.values())


def _build_asset_plan(
    creative_plan: CreativePlan,
    screenplay_plan: ScreenplayPlan,
    assets: list[dict[str, Any]],
) -> AssetPlan:
    items: list[AssetPlanItem] = []
    for mention in _asset_plan_mentions(creative_plan, screenplay_plan, assets):
        kind = mention["kind"]
        name = mention["name"]
        name_key = _asset_name_key(name)
        compatible_types = _asset_kind_types(kind)
        exact = [
            asset for asset in assets
            if asset.get("type") in compatible_types and _asset_name_key(asset.get("name")) == name_key
        ]
        candidates_with_score: list[tuple[float, dict[str, Any], str]] = []
        name_tokens = set(name_key.split())
        for asset in assets:
            if asset.get("type") not in compatible_types:
                continue
            candidate_key = _asset_name_key(asset.get("name"))
            if not candidate_key:
                continue
            if candidate_key == name_key:
                score = 1.0
                reason = "名称完全一致且资产类型兼容"
            else:
                candidate_tokens = set(candidate_key.split())
                overlap = len(name_tokens & candidate_tokens) / max(len(name_tokens | candidate_tokens), 1)
                containment = 0.7 if name_key in candidate_key or candidate_key in name_key else 0.0
                score = max(overlap, containment)
                reason = "名称存在部分重合，建议人工确认"
            if score >= 0.35:
                candidates_with_score.append((score, asset, reason))
        candidates_with_score.sort(key=lambda item: (-item[0], _text(item[1].get("name"))))
        candidates = candidates_with_score[:10]
        conflicts: list[str] = []
        reasons: list[str] = []
        same_name_other_types = sorted({
            _text(asset.get("type")) for asset in assets
            if _asset_name_key(asset.get("name")) == name_key and asset.get("type") not in compatible_types
        })
        if same_name_other_types:
            conflicts.append(f"存在同名但类型不兼容的资产卡：{', '.join(same_name_other_types)}")
        if len(exact) > 1:
            conflicts.append(f"存在 {len(exact)} 张同名资产卡，需要人工选择")
        if len(candidates) > 1 and not exact:
            conflicts.append("存在多个相似候选，自动匹配可能不稳定")
        candidate_models: list[AssetMatchCandidate] = []
        for score, asset, reason in candidates:
            candidate_conflicts = []
            if not asset.get("primary_image"):
                candidate_conflicts.append("资产卡尚未有主图")
            candidate_models.append(AssetMatchCandidate(
                asset_id=_text(asset.get("id")),
                asset_type=_text(asset.get("type")),
                asset_name=_text(asset.get("name")),
                score=round(score, 3),
                reason=reason,
                conflicts=candidate_conflicts,
            ))
        explicit_ids = set(mention["explicit_asset_ids"])
        explicit_candidates = [item for item in candidate_models if item.asset_id in explicit_ids]
        if explicit_candidates:
            match_type: AssetMatchType = "exact"
            reasons.append("镜头计划显式引用了这张资产卡")
        elif len(exact) == 1:
            match_type = "exact"
            reasons.append("找到唯一同名且类型兼容的资产卡")
        elif candidates:
            match_type = "candidate"
            reasons.append("找到相似资产卡候选")
        else:
            match_type = "new"
            reasons.append("未找到可复用的兼容资产卡，将作为新建草稿")
        if not (asset_plan_image := any(asset.get("primary_image") for asset in assets if _asset_name_key(asset.get("name")) == name_key)):
            if match_type == "exact":
                conflicts.append("匹配资产卡没有可用主图，生成前需要补齐")
        proposed_type = {"wardrobe": "prop"}.get(kind, kind)
        items.append(AssetPlanItem(
            id=f"asset-plan-item-{uuid.uuid4().hex}",
            kind=kind,
            name=name,
            description=mention["description"],
            source_refs=mention["source_refs"],
            match_type=match_type,
            candidates=candidate_models,
            proposed_asset={
                "type": proposed_type,
                "name": name,
                "description": mention["description"],
                "tags": ["director-draft", kind],
                "safe_to_create": False,
            },
            reasons=reasons,
            conflicts=conflicts,
            needs_confirmation=match_type != "exact" or bool(conflicts),
        ))
    now = _utc_now()
    return AssetPlan(
        id=f"asset-plan-{uuid.uuid4().hex}",
        screenplay_plan_id=screenplay_plan.id,
        items=items,
        created_at=now,
        updated_at=now,
    )


def _prompt_reference_from_asset(
    asset: dict[str, Any], role: str, reason: str, order: int,
) -> PromptReference:
    return PromptReference(
        asset_id=_text(asset.get("id")),
        asset_type=_text(asset.get("type")) or "unknown",
        asset_name=_text(asset.get("name")) or _text(asset.get("id")),
        role=role,
        image_path=asset.get("primary_image"),
        reason=reason,
        order=order,
    )


def _prompt_driver_request(entry: PromptPlanEntry) -> dict[str, Any]:
    return {
        "model_id": entry.model_id,
        "prompt": entry.positive_prompt,
        "negative_prompt": entry.negative_prompt,
        "reference_image_paths": [
            reference.image_path for reference in entry.reference_order if reference.image_path
        ],
        "reference_asset_ids": [reference.asset_id for reference in entry.reference_order],
        "reference_order": [reference.model_dump(mode="json") for reference in entry.reference_order],
        "extra_params": deepcopy(entry.model_capabilities),
    }


def _build_prompt_plan(
    screenplay_plan: ScreenplayPlan,
    asset_plan: AssetPlan | None,
    assets: list[dict[str, Any]],
    request: PromptPlanRequest,
) -> PromptPlan:
    assets_by_id = {asset.get("id"): asset for asset in assets if asset.get("id")}
    exact_assets_by_type_name: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for asset in assets:
        key = (_text(asset.get("type")), _asset_name_key(asset.get("name")))
        if key[0] and key[1]:
            exact_assets_by_type_name.setdefault(key, []).append(asset)
    entries: list[PromptPlanEntry] = []

    for scene in screenplay_plan.scenes:
        for shot in scene.shots:
            references: list[PromptReference] = []
            reference_ids: set[str] = set()

            def add_asset(asset: dict[str, Any] | None, role: str, reason: str) -> None:
                if not asset or not asset.get("id") or asset["id"] in reference_ids:
                    return
                reference_ids.add(asset["id"])
                references.append(_prompt_reference_from_asset(asset, role, reason, len(references)))

            if scene.screenplay_location and not _is_placeholder(scene.screenplay_location):
                location_matches = exact_assets_by_type_name.get(("location", _asset_name_key(scene.screenplay_location)), [])
                if len(location_matches) == 1:
                    add_asset(location_matches[0], "scene_location", "场景地点名称唯一匹配")
            for asset_id in shot.character_asset_ids:
                add_asset(assets_by_id.get(asset_id), "character", "镜头计划显式引用的角色")
            for asset_id in shot.prop_asset_ids:
                add_asset(assets_by_id.get(asset_id), "prop", "镜头计划显式引用的道具")

            if asset_plan:
                shot_ref = f"screenplay:{screenplay_plan.id}:scene:{scene.id}:shot:{shot.id}"
                scene_ref = f"screenplay:{screenplay_plan.id}:scene:{scene.id}"
                for item in asset_plan.items:
                    if item.match_type != "exact" or not item.candidates:
                        continue
                    if not any(reference == shot_ref or reference == scene_ref for reference in item.source_refs):
                        continue
                    candidate = assets_by_id.get(item.candidates[0].asset_id)
                    role = "scene_location" if item.kind == "location" else item.kind
                    add_asset(candidate, role, item.reasons[0] if item.reasons else "资产匹配计划中的唯一匹配")

            reference_names = ", ".join(reference.asset_name for reference in references)
            shot_type = shot.shot_type.replace("_", " ")
            positive_parts = [f"{shot_type} cinematic shot", f"Scene: {scene.name}."]
            for value in (scene.description, shot.description, shot.action):
                if value and value not in positive_parts:
                    positive_parts.append(value)
            if shot.dialogue:
                positive_parts.append(f"Dialogue context: {shot.dialogue}")
            if shot.visual_direction:
                positive_parts.append(f"Visual direction: {shot.visual_direction}")
            if reference_names:
                positive_parts.append(f"Preserve the identity and visual traits of: {reference_names}.")
            positive_prompt = " ".join(part.strip() for part in positive_parts if part.strip())
            entry = PromptPlanEntry(
                id=f"prompt-entry-{uuid.uuid4().hex}",
                scene_plan_id=scene.id,
                shot_plan_id=shot.id,
                scene_number=scene.scene_number,
                shot_name=shot.name,
                positive_prompt=positive_prompt,
                negative_prompt=request.negative_prompt,
                reference_order=references,
                model_id=request.model_id,
                model_capabilities=deepcopy(request.model_capabilities),
            )
            entry.driver_request = _prompt_driver_request(entry)
            entries.append(entry)
    now = _utc_now()
    return PromptPlan(
        id=f"prompt-plan-{uuid.uuid4().hex}",
        screenplay_plan_id=screenplay_plan.id,
        model_id=request.model_id,
        model_capabilities=deepcopy(request.model_capabilities),
        entries=entries,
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


def _load_project_timeline(project_id: str) -> dict[str, Any]:
    path = _project_dir(project_id) / "timeline.json"
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Timeline must contain an object")
        return raw
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Project timeline.json is invalid") from exc


def _save_project_json(project_id: str, filename: str, payload: Any) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / filename
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=f".{destination.stem}-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(payload, temporary_file, ensure_ascii=False, indent=2, default=str)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Could not save project {filename}") from exc


def _save_project_list(project_id: str, filename: str, records: list[dict[str, Any]]) -> None:
    _save_project_json(project_id, filename, records)


_CHANGE_FILE_NAMES = {
    "scene": "scenes.json",
    "shot": "shots.json",
    "asset": "assets.json",
    "timeline": "timeline.json",
}


def _change_field_parts(field_path: str) -> list[str]:
    parts = field_path.split(".")
    if not parts or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", part) for part in parts):
        raise HTTPException(status_code=400, detail="Invalid change field path")
    if parts[0] in {"id", "project_id", "created_at"}:
        raise HTTPException(status_code=400, detail="Identity and creation fields cannot be changed")
    return parts


def _read_change_field(record: dict[str, Any], parts: list[str]) -> Any:
    current: Any = record
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _write_change_field(record: dict[str, Any], parts: list[str], value: Any) -> None:
    current: Any = record
    for part in parts[:-1]:
        if not isinstance(current, dict):
            raise HTTPException(status_code=409, detail="Change field path does not resolve to an object")
        if part not in current:
            current[part] = {}
        current = current[part]
    if not isinstance(current, dict):
        raise HTTPException(status_code=409, detail="Change field path does not resolve to an object")
    current[parts[-1]] = deepcopy(value)


def _prepare_change_file_updates(
    project_id: str,
    changes: list[ChangeOperation],
) -> tuple[dict[str, Any], list[str]]:
    records_by_file: dict[str, Any] = {}
    conflicts: list[str] = []
    for change in changes:
        filename = _CHANGE_FILE_NAMES[change.entity_type]
        if filename not in records_by_file:
            if change.entity_type == "timeline":
                timeline_path = _project_dir(project_id) / filename
                if not timeline_path.exists():
                    conflicts.append(f"{change.id}: timeline.json 不存在")
                    continue
                records_by_file[filename] = _load_project_timeline(project_id)
            else:
                records_by_file[filename] = _load_project_list(project_id, filename)
        if change.entity_type == "timeline":
            if change.entity_id not in {project_id, "timeline"}:
                conflicts.append(f"{change.id}: timeline/{change.entity_id} 不存在")
                continue
            target = records_by_file[filename]
        else:
            target = next((record for record in records_by_file[filename] if record.get("id") == change.entity_id), None)
            if target is None:
                conflicts.append(f"{change.id}: {change.entity_type}/{change.entity_id} 不存在")
                continue
        parts = _change_field_parts(change.field_path)
        current = _read_change_field(target, parts)
        if current != change.before:
            conflicts.append(
                f"{change.id}: {change.entity_type}/{change.entity_id}.{change.field_path} 已变化，"
                f"期望 before={change.before!r}，实际为 {current!r}"
            )
            continue
        _write_change_field(target, parts, change.after)
    if conflicts:
        raise HTTPException(status_code=409, detail={"message": "Change set conflicts with current project data", "conflicts": conflicts})
    return records_by_file, [change.id for change in changes]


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


@router.post(
    "/{project_id}/sessions/{session_id}/screenplay-plans/{screenplay_plan_id}/asset-plans",
    response_model=DirectorSession,
    status_code=201,
)
async def create_asset_plan(project_id: str, session_id: str, screenplay_plan_id: str):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        screenplay_plan = _find_screenplay_plan(session, screenplay_plan_id)
        if len(session.asset_plans) >= 50:
            raise HTTPException(status_code=409, detail="Asset plan limit reached")
        creative_plan = _find_creative_plan(session, screenplay_plan.creative_plan_id)
        asset_plan = _build_asset_plan(
            creative_plan,
            screenplay_plan,
            _load_project_list(project_id, "assets.json"),
        )
        session.asset_plans.append(asset_plan)
        session.updated_at = asset_plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/screenplay-plans/{screenplay_plan_id}/prompt-plans",
    response_model=DirectorSession,
    status_code=201,
)
async def create_prompt_plan(
    project_id: str,
    session_id: str,
    screenplay_plan_id: str,
    request: PromptPlanRequest,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        screenplay_plan = _find_screenplay_plan(session, screenplay_plan_id)
        if len(session.prompt_plans) >= 50:
            raise HTTPException(status_code=409, detail="Prompt plan limit reached")
        asset_plan = next(
            (item for item in reversed(session.asset_plans) if item.screenplay_plan_id == screenplay_plan_id),
            None,
        )
        prompt_plan = _build_prompt_plan(
            screenplay_plan,
            asset_plan,
            _load_project_list(project_id, "assets.json"),
            request,
        )
        session.prompt_plans.append(prompt_plan)
        session.updated_at = prompt_plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.put(
    "/{project_id}/sessions/{session_id}/prompt-plans/{prompt_plan_id}",
    response_model=DirectorSession,
)
async def update_prompt_plan(
    project_id: str,
    session_id: str,
    prompt_plan_id: str,
    request: PromptPlanUpdateRequest,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        plan = _find_prompt_plan(session, prompt_plan_id)
        entries = [entry.model_copy(deep=True) for entry in request.entries]
        for entry in entries:
            entry.driver_request = _prompt_driver_request(entry)
        plan.entries = entries
        if entries:
            plan.model_id = entries[0].model_id
            plan.model_capabilities = deepcopy(entries[0].model_capabilities)
        plan.updated_at = _utc_now()
        session.updated_at = plan.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post("/{project_id}/sessions/{session_id}/change-sets", response_model=DirectorSession, status_code=201)
async def create_change_set(project_id: str, session_id: str, request: ChangeSetCreateRequest):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        if len(session.change_sets) >= 100:
            raise HTTPException(status_code=409, detail="Change set limit reached")
        now = _utc_now()
        changes = []
        for draft in request.changes:
            _change_field_parts(draft.field_path)
            changes.append(ChangeOperation(
                id=f"change-{uuid.uuid4().hex}",
                entity_type=draft.entity_type,
                entity_id=draft.entity_id,
                field_path=draft.field_path,
                before=deepcopy(draft.before),
                after=deepcopy(draft.after),
                reason=draft.reason,
                status="pending",
                updated_at=now,
            ))
        change_set = ChangeSet(
            id=f"change-set-{uuid.uuid4().hex}",
            title=request.title.strip() or "导演变更建议",
            source=request.source.strip() or "agent",
            changes=changes,
            created_at=now,
            updated_at=now,
        )
        session.change_sets.append(change_set)
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/change-sets/{change_set_id}/changes/{change_id}/decision",
    response_model=DirectorSession,
)
async def decide_change(
    project_id: str,
    session_id: str,
    change_set_id: str,
    change_id: str,
    request: ChangeSetDecision,
):
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        change_set = _find_change_set(session, change_set_id)
        change = next((item for item in change_set.changes if item.id == change_id), None)
        if change is None:
            raise HTTPException(status_code=404, detail="Change not found")
        if change.status != "pending":
            raise HTTPException(status_code=409, detail="Only pending changes can be decided")
        change.status = request.status
        change.updated_at = _utc_now()
        change_set.updated_at = change.updated_at
        session.updated_at = change.updated_at
        _save_sessions(project_id, sessions)
        return session


@router.post(
    "/{project_id}/sessions/{session_id}/change-sets/{change_set_id}/apply",
    response_model=ChangeSetMutationResponse,
)
async def apply_change_set(
    project_id: str,
    session_id: str,
    change_set_id: str,
    request: ChangeSetApplyRequest,
):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required before applying changes")
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        change_set = _find_change_set(session, change_set_id)
        if request.change_ids is None:
            selected = [change for change in change_set.changes if change.status == "accepted"]
        else:
            selected = []
            for change_id in request.change_ids:
                change = next((item for item in change_set.changes if item.id == change_id), None)
                if change is None:
                    raise HTTPException(status_code=404, detail=f"Change not found: {change_id}")
                if change.status != "accepted":
                    raise HTTPException(status_code=409, detail=f"Change is not accepted: {change_id}")
                selected.append(change)
        if not selected:
            raise HTTPException(status_code=409, detail="No accepted changes to apply")
        records_by_file, changed_ids = _prepare_change_file_updates(project_id, selected)
        for filename, records in records_by_file.items():
            _save_project_json(project_id, filename, records)
        now = _utc_now()
        for change in selected:
            change.status = "applied"
            change.updated_at = now
        change_set.status = "applied" if all(change.status in {"applied", "rejected"} for change in change_set.changes) else "partially_applied"
        change_set.updated_at = now
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return ChangeSetMutationResponse(session=session, changed_ids=changed_ids)


@router.post(
    "/{project_id}/sessions/{session_id}/change-sets/{change_set_id}/undo",
    response_model=ChangeSetMutationResponse,
)
async def undo_change_set(
    project_id: str,
    session_id: str,
    change_set_id: str,
    request: ChangeSetApplyRequest,
):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required before undoing changes")
    async with _session_lock(project_id):
        sessions = _load_sessions(project_id)
        session = _find_session(sessions, session_id)
        change_set = _find_change_set(session, change_set_id)
        if request.change_ids is None:
            selected = [change for change in change_set.changes if change.status == "applied"]
        else:
            selected = []
            for change_id in request.change_ids:
                change = next((item for item in change_set.changes if item.id == change_id), None)
                if change is None:
                    raise HTTPException(status_code=404, detail=f"Change not found: {change_id}")
                if change.status != "applied":
                    raise HTTPException(status_code=409, detail=f"Change is not applied: {change_id}")
                selected.append(change)
        if not selected:
            raise HTTPException(status_code=409, detail="No applied changes to undo")
        reverse_changes = [change.model_copy(update={"before": change.after, "after": change.before}) for change in selected]
        records_by_file, changed_ids = _prepare_change_file_updates(project_id, reverse_changes)
        for filename, records in records_by_file.items():
            _save_project_json(project_id, filename, records)
        now = _utc_now()
        for change in selected:
            change.status = "accepted"
            change.updated_at = now
        change_set.status = "partially_applied" if any(change.status == "applied" for change in change_set.changes) else "undone"
        change_set.updated_at = now
        session.updated_at = now
        _save_sessions(project_id, sessions)
        return ChangeSetMutationResponse(session=session, changed_ids=changed_ids)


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
