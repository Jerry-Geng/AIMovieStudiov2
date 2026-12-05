"""Persistent fixed-grid storyboards for project shot planning."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, cast

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, model_validator


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_BOARD_LOCKS: dict[str, asyncio.Lock] = {}
_SCHEMA_VERSION = 1
_BOARD_FILENAME = "storyboards.json"
_HISTORY_LIMIT = 20
BoardSize = Literal[9, 25]


class StoryboardCell(BaseModel):
    slot_id: str = Field(min_length=1, max_length=32)
    shot_id: str | None = Field(default=None, min_length=1, max_length=128)


class StoryboardBoard(BaseModel):
    project_id: str
    layout_size: BoardSize
    revision: int = Field(ge=0)
    cells: List[StoryboardCell]
    updated_at: str = ""
    can_undo: bool = False


class StoryboardUpdateRequest(BaseModel):
    layout_size: BoardSize
    cells: List[StoryboardCell] = Field(min_length=9, max_length=25)
    expected_revision: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_slots(self) -> "StoryboardUpdateRequest":
        expected = _slot_ids(self.layout_size)
        actual = [cell.slot_id for cell in self.cells]
        if len(actual) != self.layout_size or set(actual) != expected or len(set(actual)) != len(actual):
            raise ValueError(f"Storyboard must contain exactly {self.layout_size} stable slots")
        return self


class StoryboardUndoRequest(BaseModel):
    layout_size: BoardSize
    expected_revision: int | None = Field(default=None, ge=0)


def _slot_ids(layout_size: int) -> set[str]:
    return {f"slot-{index:02d}" for index in range(1, layout_size + 1)}


def _parse_board_size(value: int) -> BoardSize:
    if value not in {9, 25}:
        raise HTTPException(status_code=422, detail="Storyboard layout_size must be 9 or 25")
    return cast(BoardSize, value)


def _empty_cells(layout_size: BoardSize) -> list[StoryboardCell]:
    return [StoryboardCell(slot_id=slot_id) for slot_id in sorted(_slot_ids(layout_size))]


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _lock(project_id: str) -> asyncio.Lock:
    return _BOARD_LOCKS.setdefault(project_id, asyncio.Lock())


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_cells(raw: Any, layout_size: BoardSize) -> list[StoryboardCell]:
    if not isinstance(raw, list):
        raise ValueError("Storyboard cells must be a list")
    cells = [StoryboardCell.model_validate(cell) for cell in raw]
    expected = _slot_ids(layout_size)
    actual = [cell.slot_id for cell in cells]
    if len(actual) != layout_size or set(actual) != expected or len(set(actual)) != len(actual):
        raise ValueError(f"Storyboard must contain exactly {layout_size} stable slots")
    return cells


def _new_board(project_id: str, layout_size: BoardSize) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "layout_size": layout_size,
        "revision": 0,
        "cells": [cell.model_dump(mode="json") for cell in _empty_cells(layout_size)],
        "undo_stack": [],
        "updated_at": "",
    }


def _load_store(project_id: str) -> dict[str, Any]:
    path = _project_dir(project_id) / _BOARD_FILENAME
    if not path.exists():
        return {"schema_version": _SCHEMA_VERSION, "boards": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Storyboard state is invalid") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != _SCHEMA_VERSION or not isinstance(payload.get("boards"), dict):
        raise HTTPException(status_code=500, detail="Storyboard state is invalid")
    return payload


def _load_board(project_id: str, store: dict[str, Any], layout_size: BoardSize) -> dict[str, Any]:
    raw = store["boards"].get(str(layout_size))
    if raw is None:
        return _new_board(project_id, layout_size)
    if not isinstance(raw, dict):
        raise HTTPException(status_code=500, detail="Storyboard board is invalid")
    try:
        cells = _validate_cells(raw.get("cells"), layout_size)
        undo_stack_raw = raw.get("undo_stack", [])
        if not isinstance(undo_stack_raw, list) or len(undo_stack_raw) > _HISTORY_LIMIT:
            raise ValueError("Storyboard undo stack is invalid")
        undo_stack = [
            [cell.model_dump(mode="json") for cell in _validate_cells(snapshot, layout_size)]
            for snapshot in undo_stack_raw
        ]
        revision = raw.get("revision", 0)
        if not isinstance(revision, int) or revision < 0:
            raise ValueError("Storyboard revision is invalid")
        return {
            "project_id": project_id,
            "layout_size": layout_size,
            "revision": revision,
            "cells": [cell.model_dump(mode="json") for cell in cells],
            "undo_stack": undo_stack,
            "updated_at": str(raw.get("updated_at", "")),
        }
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="Storyboard board is invalid") from exc


def _response(board: dict[str, Any]) -> StoryboardBoard:
    return StoryboardBoard(
        project_id=board["project_id"],
        layout_size=board["layout_size"],
        revision=board["revision"],
        cells=board["cells"],
        updated_at=board.get("updated_at", ""),
        can_undo=bool(board.get("undo_stack")),
    )


def _save_store(project_id: str, store: dict[str, Any]) -> None:
    project_dir = _project_dir(project_id)
    destination = project_dir / _BOARD_FILENAME
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=project_dir,
            prefix=".storyboards-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(store, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save storyboard state") from exc


def _project_shot_ids(project_id: str) -> set[str]:
    path = _project_dir(project_id) / "shots.json"
    if not path.exists():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Project shots.json is invalid") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="Project shots.json is invalid")
    return {str(item.get("id")) for item in payload if isinstance(item, dict) and item.get("id")}


def _validate_shot_references(project_id: str, cells: list[StoryboardCell]) -> None:
    known_ids = _project_shot_ids(project_id)
    unknown = sorted({cell.shot_id for cell in cells if cell.shot_id and cell.shot_id not in known_ids})
    if unknown:
        raise HTTPException(status_code=422, detail=f"Storyboard references unknown shot: {unknown[0]}")


@router.get("/{project_id}", response_model=StoryboardBoard)
async def get_storyboard(project_id: str, layout_size: int = Query(default=9, ge=9, le=25)):
    _project_dir(project_id)
    board_size = _parse_board_size(layout_size)
    async with _lock(project_id):
        return _response(_load_board(project_id, _load_store(project_id), board_size))


@router.put("/{project_id}", response_model=StoryboardBoard)
async def update_storyboard(project_id: str, request: StoryboardUpdateRequest):
    _project_dir(project_id)
    _validate_shot_references(project_id, request.cells)
    async with _lock(project_id):
        store = _load_store(project_id)
        board = _load_board(project_id, store, request.layout_size)
        if request.expected_revision is not None and request.expected_revision != board["revision"]:
            raise HTTPException(status_code=409, detail="Storyboard revision is stale; reload before saving")
        current_cells = _validate_cells(board["cells"], request.layout_size)
        if current_cells == request.cells:
            return _response(board)
        undo_stack = [*board.get("undo_stack", []), [cell.model_dump(mode="json") for cell in current_cells]][-_HISTORY_LIMIT:]
        board.update({
            "cells": [cell.model_dump(mode="json") for cell in request.cells],
            "revision": board["revision"] + 1,
            "undo_stack": undo_stack,
            "updated_at": _utc_now(),
        })
        store["boards"][str(request.layout_size)] = board
        _save_store(project_id, store)
        return _response(board)


@router.post("/{project_id}/undo", response_model=StoryboardBoard)
async def undo_storyboard(project_id: str, request: StoryboardUndoRequest):
    _project_dir(project_id)
    async with _lock(project_id):
        store = _load_store(project_id)
        board = _load_board(project_id, store, request.layout_size)
        if request.expected_revision is not None and request.expected_revision != board["revision"]:
            raise HTTPException(status_code=409, detail="Storyboard revision is stale; reload before undoing")
        undo_stack = board.get("undo_stack", [])
        if not undo_stack:
            raise HTTPException(status_code=409, detail="Storyboard has no recoverable change")
        previous_cells = undo_stack[-1]
        board.update({
            "cells": deepcopy(previous_cells),
            "revision": board["revision"] + 1,
            "undo_stack": undo_stack[:-1],
            "updated_at": _utc_now(),
        })
        store["boards"][str(request.layout_size)] = board
        _save_store(project_id, store)
        return _response(board)
