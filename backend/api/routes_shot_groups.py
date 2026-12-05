"""Persistent ordered shot groups and group-level video submissions."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from api import routes_queues, routes_storyboards


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_GROUP_LOCKS: dict[str, asyncio.Lock] = {}
_SCHEMA_VERSION = 1
_GROUP_FILENAME = "shot_groups.json"


class ShotGroupItemInput(BaseModel):
    shot_id: str | None = Field(default=None, max_length=128)
    image_path: str | None = Field(default=None, max_length=4_096)
    name: str = Field(default="", max_length=256)
    source_slot_id: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def require_source(self) -> "ShotGroupItemInput":
        if not self.shot_id and not self.image_path:
            raise ValueError("Shot group items require shot_id or image_path")
        return self


class ShotGroupItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    shot_id: str | None = Field(default=None, max_length=128)
    image_path: str | None = Field(default=None, max_length=4_096)
    name: str = Field(min_length=1, max_length=256)
    scene_id: str | None = Field(default=None, max_length=128)
    source_slot_id: str | None = Field(default=None, max_length=32)


class ShotGroupSubmission(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    queue_batch_id: str = Field(min_length=1, max_length=128)
    shot_ids: List[str] = Field(min_length=1, max_length=5_000)
    item_ids: List[str] = Field(min_length=1, max_length=5_000)
    model_id: str = Field(min_length=1, max_length=256)
    duration_seconds: float = Field(gt=0, le=30)
    resolution: Literal["native", "fast"] = "native"
    created_at: str = ""


class ShotGroup(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    project_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    source: Literal["shots", "storyboard", "images"]
    source_layout_size: Literal[9, 25] | None = None
    items: List[ShotGroupItem] = Field(min_length=1, max_length=5_000)
    submissions: List[ShotGroupSubmission] = Field(default_factory=list, max_length=100)
    revision: int = Field(default=0, ge=0)
    created_at: str = ""
    updated_at: str = ""


class ShotGroupCreateRequest(BaseModel):
    name: str = Field(default="分镜组", max_length=256)
    items: List[ShotGroupItemInput] = Field(min_length=1, max_length=5_000)


class ShotGroupFromStoryboardRequest(BaseModel):
    name: str = Field(default="故事板分镜组", max_length=256)
    layout_size: Literal[9, 25] = 9


class ShotGroupUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    ordered_item_ids: List[str] | None = Field(default=None, min_length=1, max_length=5_000)
    item_names: Dict[str, str] = Field(default_factory=dict, max_length=5_000)


class ShotGroupSortRequest(BaseModel):
    mode: Literal["scene", "name"] = "scene"


class ShotGroupBatchVideoRequest(BaseModel):
    model_id: str = Field(min_length=1, max_length=256)
    duration_seconds: float = Field(default=5, gt=0, le=30)
    resolution: Literal["native", "fast"] = "native"


class ShotGroupBatchVideoResponse(BaseModel):
    group: ShotGroup
    queue: Dict[str, Any]
    submission_id: str


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _lock(project_id: str) -> asyncio.Lock:
    return _GROUP_LOCKS.setdefault(project_id, asyncio.Lock())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _load_shots(project_id: str) -> list[dict[str, Any]]:
    path = _project_dir(project_id) / "shots.json"
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Project shots.json is invalid") from exc
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise HTTPException(status_code=500, detail="Project shots.json is invalid")
    return raw


def _load_store(project_id: str) -> dict[str, Any]:
    path = _project_dir(project_id) / _GROUP_FILENAME
    if not path.exists():
        return {"schema_version": _SCHEMA_VERSION, "groups": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Shot group state is invalid") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != _SCHEMA_VERSION or not isinstance(raw.get("groups"), list):
        raise HTTPException(status_code=500, detail="Shot group state is invalid")
    try:
        groups = [ShotGroup.model_validate(item) for item in raw["groups"]]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="Shot group state is invalid") from exc
    return {"schema_version": _SCHEMA_VERSION, "groups": groups}


def _save_store(project_id: str, store: dict[str, Any]) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / _GROUP_FILENAME
    temporary_path: Path | None = None
    payload = {
        "schema_version": _SCHEMA_VERSION,
        "groups": [group.model_dump(mode="json") for group in store["groups"]],
    }
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=".shot-groups-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(payload, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save shot group state") from exc


def _find_group(groups: list[ShotGroup], group_id: str) -> ShotGroup:
    group = next((item for item in groups if item.id == group_id), None)
    if group is None:
        raise HTTPException(status_code=404, detail="Shot group not found")
    return group


def _shot_map(project_id: str) -> dict[str, dict[str, Any]]:
    return {str(shot["id"]): shot for shot in _load_shots(project_id) if shot.get("id")}


def _item_from_input(item: ShotGroupItemInput, shots: dict[str, dict[str, Any]]) -> ShotGroupItem:
    shot = shots.get(item.shot_id) if item.shot_id else None
    if item.shot_id and shot is None:
        raise HTTPException(status_code=422, detail=f"Unknown shot: {item.shot_id}")
    if shot:
        name = item.name.strip() or str(shot.get("name") or item.shot_id)
        image_path = item.image_path or shot.get("frame_image_path")
        return ShotGroupItem(
            id=f"group-item-{uuid.uuid4().hex}",
            shot_id=item.shot_id,
            image_path=image_path,
            name=name,
            scene_id=shot.get("scene_id"),
            source_slot_id=item.source_slot_id,
        )
    return ShotGroupItem(
        id=f"group-item-{uuid.uuid4().hex}",
        image_path=item.image_path,
        name=item.name.strip() or Path(item.image_path or "image").stem or "图片",
        source_slot_id=item.source_slot_id,
    )


def _new_group(
    project_id: str,
    request: ShotGroupCreateRequest,
    shots: dict[str, dict[str, Any]],
    *,
    source: Literal["shots", "storyboard", "images"],
    source_layout_size: Literal[9, 25] | None = None,
) -> ShotGroup:
    now = _now()
    return ShotGroup(
        id=f"shot-group-{uuid.uuid4().hex}",
        project_id=project_id,
        name=request.name.strip() or "分镜组",
        source=source,
        source_layout_size=source_layout_size,
        items=[_item_from_input(item, shots) for item in request.items],
        created_at=now,
        updated_at=now,
    )


def _scene_order(project_id: str) -> dict[str, int]:
    path = _project_dir(project_id) / "scenes.json"
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, list):
        return {}
    ordered = sorted(enumerate(raw), key=lambda pair: (pair[1].get("sequence_order", 0), pair[0]) if isinstance(pair[1], dict) else (pair[0], pair[0]))
    return {str(item.get("id")): index for index, (_, item) in enumerate(ordered) if isinstance(item, dict) and item.get("id")}


def _group_video_request(group: ShotGroup, shots: dict[str, dict[str, Any]], request: ShotGroupBatchVideoRequest) -> tuple[dict[str, Any], list[str]]:
    scene_shots: OrderedDict[str, list[str]] = OrderedDict()
    seen_shots: set[str] = set()
    ordered_shot_ids: list[str] = []
    missing_items: list[str] = []
    for item in group.items:
        if not item.shot_id:
            missing_items.append(item.id)
            continue
        shot = shots.get(item.shot_id)
        if not shot or shot.get("hidden"):
            missing_items.append(item.id)
            continue
        scene_id = shot.get("scene_id")
        if not isinstance(scene_id, str) or not scene_id:
            missing_items.append(item.id)
            continue
        if item.shot_id not in seen_shots:
            scene_shots.setdefault(scene_id, []).append(item.shot_id)
            seen_shots.add(item.shot_id)
            ordered_shot_ids.append(item.shot_id)
    if missing_items:
        raise HTTPException(status_code=422, detail={"message": "Group contains items that cannot enter the video queue", "item_ids": missing_items})
    if not scene_shots:
        raise HTTPException(status_code=422, detail="Shot group has no video-capable shot items")
    return {
        "modelId": request.model_id,
        "durationSeconds": request.duration_seconds,
        "resolution": request.resolution,
        "scenes": [{"sceneId": scene_id, "shotIds": shot_ids} for scene_id, shot_ids in scene_shots.items()],
    }, ordered_shot_ids


@router.get("/{project_id}", response_model=List[ShotGroup])
async def list_shot_groups(project_id: str):
    _project_dir(project_id)
    async with _lock(project_id):
        return _load_store(project_id)["groups"]


@router.post("/{project_id}", response_model=ShotGroup, status_code=201)
async def create_shot_group(project_id: str, request: ShotGroupCreateRequest):
    _project_dir(project_id)
    shots = _shot_map(project_id)
    source: Literal["shots", "storyboard", "images"] = "images" if all(not item.shot_id for item in request.items) else "shots"
    group = _new_group(project_id, request, shots, source=source)
    async with _lock(project_id):
        store = _load_store(project_id)
        store["groups"].append(group)
        _save_store(project_id, store)
    return group


@router.post("/{project_id}/from-storyboard", response_model=ShotGroup, status_code=201)
async def create_shot_group_from_storyboard(project_id: str, request: ShotGroupFromStoryboardRequest):
    _project_dir(project_id)
    board_store = routes_storyboards._load_store(project_id)
    board = routes_storyboards._load_board(project_id, board_store, request.layout_size)
    shot_ids = [cell["shot_id"] for cell in board["cells"] if cell.get("shot_id")]
    if not shot_ids:
        raise HTTPException(status_code=422, detail="Storyboard has no shot images to split into a group")
    group_request = ShotGroupCreateRequest(
        name=request.name,
        items=[ShotGroupItemInput(shot_id=shot_id, source_slot_id=cell["slot_id"]) for cell, shot_id in zip(
            [cell for cell in board["cells"] if cell.get("shot_id")], shot_ids,
        )],
    )
    group = _new_group(project_id, group_request, _shot_map(project_id), source="storyboard", source_layout_size=request.layout_size)
    async with _lock(project_id):
        store = _load_store(project_id)
        store["groups"].append(group)
        _save_store(project_id, store)
    return group


@router.get("/{project_id}/{group_id}", response_model=ShotGroup)
async def get_shot_group(project_id: str, group_id: str):
    _project_dir(project_id)
    async with _lock(project_id):
        return _find_group(_load_store(project_id)["groups"], group_id)


@router.put("/{project_id}/{group_id}", response_model=ShotGroup)
async def update_shot_group(project_id: str, group_id: str, request: ShotGroupUpdateRequest):
    _project_dir(project_id)
    async with _lock(project_id):
        store = _load_store(project_id)
        group = _find_group(store["groups"], group_id)
        by_id = {item.id: item for item in group.items}
        if request.ordered_item_ids is not None:
            if len(request.ordered_item_ids) != len(group.items) or set(request.ordered_item_ids) != set(by_id):
                raise HTTPException(status_code=422, detail="ordered_item_ids must contain every group item exactly once")
            group.items = [by_id[item_id] for item_id in request.ordered_item_ids]
        unknown_names = set(request.item_names) - set(by_id)
        if unknown_names:
            raise HTTPException(status_code=422, detail=f"Unknown group item: {sorted(unknown_names)[0]}")
        for item_id, name in request.item_names.items():
            normalized = name.strip()
            if not normalized:
                raise HTTPException(status_code=422, detail=f"Group item name cannot be empty: {item_id}")
            by_id[item_id].name = normalized[:256]
        if request.name is not None:
            group.name = request.name.strip() or group.name
        group.revision += 1
        group.updated_at = _now()
        _save_store(project_id, store)
        return group


@router.post("/{project_id}/{group_id}/sort", response_model=ShotGroup)
async def sort_shot_group(project_id: str, group_id: str, request: ShotGroupSortRequest):
    _project_dir(project_id)
    scene_order = _scene_order(project_id)
    async with _lock(project_id):
        store = _load_store(project_id)
        group = _find_group(store["groups"], group_id)
        if request.mode == "name":
            group.items.sort(key=lambda item: (item.name.casefold(), item.id))
        else:
            shot_order = {str(shot.get("id")): (shot.get("sequence_order", 0), index) for index, shot in enumerate(_load_shots(project_id))}
            group.items.sort(key=lambda item: (
                scene_order.get(item.scene_id or "", 10_000),
                shot_order.get(item.shot_id or "", (10_000, 10_000)),
                item.id,
            ))
        group.revision += 1
        group.updated_at = _now()
        _save_store(project_id, store)
        return group


@router.post("/{project_id}/{group_id}/batch-video", response_model=ShotGroupBatchVideoResponse, status_code=202)
async def submit_shot_group_video(project_id: str, group_id: str, request: ShotGroupBatchVideoRequest):
    _project_dir(project_id)
    async with _lock(project_id):
        group = _find_group(_load_store(project_id)["groups"], group_id)
        queue_request, shot_ids = _group_video_request(group, _shot_map(project_id), request)
        item_ids = [item.id for item in group.items]

    queue = await routes_queues.start_project_queue(project_id, "video", queue_request)
    queue_state = queue.get("state") if isinstance(queue, dict) else None
    queue_batch_id = queue_state.get("batchId") if isinstance(queue_state, dict) else None
    if not isinstance(queue_batch_id, str) or not queue_batch_id:
        raise HTTPException(status_code=502, detail="Video queue did not return a batch id")
    submission = ShotGroupSubmission(
        id=f"group-submission-{uuid.uuid4().hex}",
        queue_batch_id=queue_batch_id,
        shot_ids=shot_ids,
        item_ids=item_ids,
        model_id=request.model_id,
        duration_seconds=request.duration_seconds,
        resolution=request.resolution,
        created_at=_now(),
    )
    async with _lock(project_id):
        store = _load_store(project_id)
        group = _find_group(store["groups"], group_id)
        group.submissions.append(submission)
        group.revision += 1
        group.updated_at = _now()
        _save_store(project_id, store)
        return ShotGroupBatchVideoResponse(group=group, queue=queue, submission_id=submission.id)
