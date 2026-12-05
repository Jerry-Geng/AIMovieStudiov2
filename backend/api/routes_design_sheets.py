"""Reviewable design-sheet records for role and world assets."""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

DesignPurpose = Literal[
    "primary", "turnaround", "front", "side", "back", "three_quarter",
    "expression", "wardrobe", "location", "prop", "style", "effect", "other",
]
DesignStatus = Literal["draft", "approved", "rejected"]


class DesignSheetCreateRequest(BaseModel):
    asset_id: str = Field(min_length=1, max_length=128)
    purpose: DesignPurpose
    path: str = Field(min_length=1, max_length=2048)
    source: Dict[str, Any] = Field(default_factory=dict)
    status: DesignStatus = "draft"
    notes: str = Field(default="", max_length=2000)

    @field_validator("path", "notes")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("design sheet text cannot contain a NUL byte")
        return value.strip()


class DesignSheetUpdateRequest(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    purpose: Optional[DesignPurpose] = None
    status: Optional[DesignStatus] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    source: Optional[Dict[str, Any]] = None

    @field_validator("notes")
    @classmethod
    def validate_notes(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("design sheet notes cannot contain a NUL byte")
        return value.strip() if value is not None else None


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _sheets_path(project_id: str) -> Path:
    return _project_dir(project_id) / "design_sheets.json"


def _load_sheets(project_id: str) -> List[dict]:
    path = _sheets_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read design sheets: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("sheets"), list):
        return payload["sheets"]
    return payload if isinstance(payload, list) else []


def _save_sheets(project_id: str, sheets: List[dict]) -> None:
    path = _sheets_path(project_id)
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps({"version": 1, "sheets": sheets}, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp_path.replace(path)


def _asset_exists(project_id: str, asset_id: str) -> bool:
    path = _project_dir(project_id) / "assets.json"
    if not path.exists():
        return False
    try:
        assets = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read assets: {exc}") from exc
    return isinstance(assets, list) and any(isinstance(asset, dict) and asset.get("id") == asset_id for asset in assets)


def _public(sheet: dict) -> dict:
    return dict(sheet)


@router.get("/{project_id}/{asset_id}")
async def list_design_sheets(project_id: str, asset_id: str):
    _project_dir(project_id)
    if not _asset_exists(project_id, asset_id):
        raise HTTPException(status_code=404, detail="Asset not found")
    sheets = [sheet for sheet in _load_sheets(project_id) if sheet.get("asset_id") == asset_id]
    sheets.sort(key=lambda sheet: (sheet.get("purpose", ""), int(sheet.get("version", 0)), sheet.get("created_at", "")))
    return {"project_id": project_id, "asset_id": asset_id, "sheets": [_public(sheet) for sheet in sheets]}


@router.post("/{project_id}")
async def create_design_sheet(project_id: str, request: DesignSheetCreateRequest):
    _project_dir(project_id)
    if not _asset_exists(project_id, request.asset_id):
        raise HTTPException(status_code=404, detail="Asset not found")
    async with _vault_write_lock():
        sheets = _load_sheets(project_id)
        current_version = max((int(sheet.get("version", 0)) for sheet in sheets if sheet.get("asset_id") == request.asset_id and sheet.get("purpose") == request.purpose), default=0)
        now = datetime.utcnow().isoformat()
        sheet = {
            "id": f"design-{uuid.uuid4().hex[:12]}",
            "asset_id": request.asset_id,
            "purpose": request.purpose,
            "path": request.path,
            "version": current_version + 1,
            "revision": 1,
            "status": request.status,
            "source": request.source,
            "notes": request.notes,
            "created_at": now,
            "updated_at": now,
        }
        sheets.append(sheet)
        _save_sheets(project_id, sheets)
        return _public(sheet)


@router.put("/{project_id}/{asset_id}/{sheet_id}")
async def update_design_sheet(project_id: str, asset_id: str, sheet_id: str, request: DesignSheetUpdateRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        sheets = _load_sheets(project_id)
        sheet = next((item for item in sheets if item.get("id") == sheet_id and item.get("asset_id") == asset_id), None)
        if not sheet:
            raise HTTPException(status_code=404, detail="Design sheet not found")
        current_revision = int(sheet.get("revision", 1))
        if request.expected_revision is not None and request.expected_revision != current_revision:
            raise HTTPException(status_code=409, detail={"message": "Design sheet changed in another session", "current_revision": current_revision})
        updates = request.model_dump(exclude_none=True, exclude={"expected_revision"})
        if "purpose" in updates and updates["purpose"] != sheet.get("purpose"):
            if any(item.get("asset_id") == asset_id and item.get("purpose") == updates["purpose"] and item.get("id") != sheet_id for item in sheets):
                raise HTTPException(status_code=409, detail="A design sheet with this purpose already exists for the asset")
        sheet.update(updates)
        sheet["revision"] = current_revision + 1
        sheet["updated_at"] = datetime.utcnow().isoformat()
        _save_sheets(project_id, sheets)
        return _public(sheet)
