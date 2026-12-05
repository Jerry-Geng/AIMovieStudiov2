"""Versioned role and world-building cards.

World cards are project metadata, not generated media.  They can be scoped to
one project or marked shared so another project can reference the same
character, location, prop or style bible without copying its history.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

WorldCardKind = Literal["character", "location", "prop", "style", "vehicle", "effect"]
WorldCardScope = Literal["project", "shared"]


class WorldCardState(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class WorldCardRelationship(BaseModel):
    target_name: str = Field(min_length=1, max_length=120)
    relation: str = Field(min_length=1, max_length=200)
    target_card_id: Optional[str] = Field(default=None, max_length=128)


class WorldCardCreateRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
    kind: WorldCardKind
    name: str = Field(min_length=1, max_length=200)
    scope: WorldCardScope = "project"
    linked_asset_id: Optional[str] = Field(default=None, max_length=128)
    project_ids: List[str] = Field(default_factory=list, max_length=64)
    summary: str = Field(default="", max_length=4000)
    traits: List[str] = Field(default_factory=list, max_length=64)
    wardrobe_states: List[WorldCardState] = Field(default_factory=list, max_length=64)
    relationships: List[WorldCardRelationship] = Field(default_factory=list, max_length=64)
    timeline_states: List[WorldCardState] = Field(default_factory=list, max_length=64)
    style_bible: Dict[str, str] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=4000)

    @field_validator("project_id", "name", "summary", "notes")
    @classmethod
    def strip_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("world card text cannot contain a NUL byte")
        return value.strip()


class WorldCardUpdateRequest(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    kind: Optional[WorldCardKind] = None
    scope: Optional[WorldCardScope] = None
    linked_asset_id: Optional[str] = Field(default=None, max_length=128)
    project_ids: Optional[List[str]] = Field(default=None, max_length=64)
    summary: Optional[str] = Field(default=None, max_length=4000)
    traits: Optional[List[str]] = Field(default=None, max_length=64)
    wardrobe_states: Optional[List[WorldCardState]] = Field(default=None, max_length=64)
    relationships: Optional[List[WorldCardRelationship]] = Field(default=None, max_length=64)
    timeline_states: Optional[List[WorldCardState]] = Field(default=None, max_length=64)
    style_bible: Optional[Dict[str, str]] = None
    notes: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("name", "summary", "notes")
    @classmethod
    def strip_optional_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("world card text cannot contain a NUL byte")
        return value.strip() if value is not None else None


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _cards_path() -> Path:
    return VAULT_DIR / "world_cards.json"


def _load_cards() -> List[dict]:
    path = _cards_path()
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read world cards: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("cards"), list):
        return payload["cards"]
    return payload if isinstance(payload, list) else []


def _save_cards(cards: List[dict]) -> None:
    path = _cards_path()
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps({"version": 1, "cards": cards}, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp_path.replace(path)


def _card_id_is_safe(card_id: str) -> bool:
    return bool(card_id) and card_id not in {".", ".."} and "/" not in card_id and "\\" not in card_id


def _find_card(cards: List[dict], card_id: str) -> Optional[dict]:
    return next((card for card in cards if card.get("id") == card_id), None)


def _visible(card: dict, project_id: str) -> bool:
    return card.get("scope") == "shared" or card.get("project_id") == project_id or project_id in (card.get("project_ids") or [])


def _assert_visible(card: Optional[dict], project_id: str) -> dict:
    if not card or not _visible(card, project_id):
        raise HTTPException(status_code=404, detail="World card not found")
    return card


def _asset_exists(project_id: str, asset_id: Optional[str]) -> bool:
    if not asset_id:
        return True
    path = _project_dir(project_id) / "assets.json"
    if not path.exists():
        return False
    try:
        assets = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read assets: {exc}") from exc
    return any(isinstance(asset, dict) and asset.get("id") == asset_id for asset in assets if isinstance(assets, list))


def _snapshot(card: dict) -> dict:
    fields = (
        "id", "project_id", "kind", "name", "scope", "linked_asset_id", "project_ids",
        "summary", "traits", "wardrobe_states", "relationships", "timeline_states", "style_bible", "notes",
    )
    return {field: card.get(field) for field in fields}


def _public(card: dict, include_versions: bool = False) -> dict:
    payload = dict(card)
    versions = payload.pop("versions", [])
    payload["history_count"] = len(versions)
    if include_versions:
        payload["versions"] = versions
    return payload


def _create_card(request: WorldCardCreateRequest) -> dict:
    now = datetime.utcnow().isoformat()
    card = {
        "id": f"world-card-{uuid.uuid4().hex[:12]}",
        "project_id": request.project_id,
        "kind": request.kind,
        "name": request.name,
        "scope": request.scope,
        "linked_asset_id": request.linked_asset_id,
        "project_ids": list(dict.fromkeys(request.project_ids)),
        "summary": request.summary,
        "traits": request.traits,
        "wardrobe_states": [item.model_dump() for item in request.wardrobe_states],
        "relationships": [item.model_dump() for item in request.relationships],
        "timeline_states": [item.model_dump() for item in request.timeline_states],
        "style_bible": request.style_bible,
        "notes": request.notes,
        "revision": 1,
        "updated_at": now,
        "versions": [],
    }
    card["versions"].append({"revision": 1, "updated_at": now, "snapshot": _snapshot(card)})
    return card


def _validate_update(project_id: str, linked_asset_id: Optional[str]) -> None:
    if linked_asset_id and not _asset_exists(project_id, linked_asset_id):
        raise HTTPException(status_code=422, detail=f"Asset not found in project: {linked_asset_id}")


@router.get("/{project_id}")
async def list_world_cards(project_id: str, kind: Optional[WorldCardKind] = Query(default=None)):
    _project_dir(project_id)
    cards = [_public(card) for card in _load_cards() if _visible(card, project_id) and (kind is None or card.get("kind") == kind)]
    cards.sort(key=lambda card: (card.get("name", "").lower(), card.get("id", "")))
    return {"project_id": project_id, "cards": cards}


@router.post("", include_in_schema=False)
@router.post("/")
async def create_world_card(request: WorldCardCreateRequest):
    _project_dir(request.project_id)
    _validate_update(request.project_id, request.linked_asset_id)
    async with _vault_write_lock():
        cards = _load_cards()
        if any(card.get("project_id") == request.project_id and card.get("name") == request.name for card in cards):
            raise HTTPException(status_code=409, detail="A world card with this name already exists in the project")
        card = _create_card(request)
        cards.append(card)
        _save_cards(cards)
        return _public(card)


@router.get("/{project_id}/{card_id}")
async def get_world_card(project_id: str, card_id: str):
    _project_dir(project_id)
    if not _card_id_is_safe(card_id):
        raise HTTPException(status_code=400, detail="Invalid world card id")
    card = _assert_visible(_find_card(_load_cards(), card_id), project_id)
    return _public(card)


@router.get("/{project_id}/{card_id}/history")
async def get_world_card_history(project_id: str, card_id: str):
    _project_dir(project_id)
    if not _card_id_is_safe(card_id):
        raise HTTPException(status_code=400, detail="Invalid world card id")
    card = _assert_visible(_find_card(_load_cards(), card_id), project_id)
    return {
        "project_id": project_id,
        "card_id": card_id,
        "revision": card.get("revision", 1),
        "versions": card.get("versions", []),
    }


@router.put("/{project_id}/{card_id}")
async def update_world_card(project_id: str, card_id: str, request: WorldCardUpdateRequest):
    _project_dir(project_id)
    if not _card_id_is_safe(card_id):
        raise HTTPException(status_code=400, detail="Invalid world card id")
    async with _vault_write_lock():
        cards = _load_cards()
        card = _assert_visible(_find_card(cards, card_id), project_id)
        if card.get("project_id") != project_id:
            raise HTTPException(status_code=403, detail="Only the owning project can edit this world card")
        current_revision = int(card.get("revision", 1))
        if request.expected_revision is not None and request.expected_revision != current_revision:
            raise HTTPException(status_code=409, detail={"message": "World card changed in another session", "current_revision": current_revision})
        if request.linked_asset_id is not None:
            _validate_update(project_id, request.linked_asset_id)
        updates = request.model_dump(exclude_none=True, exclude={"expected_revision"})
        for key in ("wardrobe_states", "relationships", "timeline_states"):
            if key in updates:
                updates[key] = [item.model_dump() if isinstance(item, BaseModel) else item for item in updates[key]]
        updates.pop("expected_revision", None)
        card.update(updates)
        card["revision"] = current_revision + 1
        card["updated_at"] = datetime.utcnow().isoformat()
        card.setdefault("versions", []).append({
            "revision": card["revision"],
            "updated_at": card["updated_at"],
            "snapshot": _snapshot(card),
        })
        card["versions"] = card["versions"][-50:]
        _save_cards(cards)
        return _public(card)
