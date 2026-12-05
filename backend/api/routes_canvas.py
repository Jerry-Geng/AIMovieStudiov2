"""Project canvas layout persistence."""

import json
import os
import tempfile
from pathlib import Path
from typing import Dict, List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from core.schemas.production_graph import ProductionGraph, migrate_production_graph

router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"


class CanvasPosition(BaseModel):
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)


class CanvasNote(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(default="", max_length=10_000)


class CanvasManualEdge(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)


class CanvasViewport(BaseModel):
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    zoom: float = Field(gt=0, le=10)


class CanvasState(BaseModel):
    graph: ProductionGraph = Field(default_factory=ProductionGraph)
    positions: Dict[str, CanvasPosition] = Field(default_factory=dict)
    notes: List[CanvasNote] = Field(default_factory=list, max_length=500)
    edges: List[CanvasManualEdge] = Field(default_factory=list, max_length=2_000)
    viewport: CanvasViewport = Field(
        default_factory=lambda: CanvasViewport(x=0, y=0, zoom=1)
    )


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


@router.get("/{project_id}", response_model=CanvasState)
async def get_canvas_state(project_id: str):
    project_dir = _project_dir(project_id)
    state_file = project_dir / "canvas.json"
    if not state_file.exists():
        return CanvasState()
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
        payload["graph"] = migrate_production_graph(payload.get("graph")).model_dump(mode="json")
        return CanvasState.model_validate(payload)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail="Canvas state is invalid") from exc


@router.put("/{project_id}", response_model=CanvasState)
async def save_canvas_state(project_id: str, state: CanvasState):
    project_dir = _project_dir(project_id)
    state_file = project_dir / "canvas.json"
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=project_dir,
            prefix=".canvas-",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(state.model_dump_json(indent=2))
            temporary_file.write("\n")
        os.replace(temporary_path, state_file)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save canvas state") from exc
    return state
