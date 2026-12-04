"""
Screenplay Routes - Import Fountain-format screenplays.

Parses a Fountain screenplay and creates scenes in the project, storing the
parsed shot breakdown on each scene as a reference for manually building shots.
"""

import hashlib
import json
import uuid
from pathlib import Path
from typing import List, Optional, Dict, Any
from datetime import datetime

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, Field

from core.logic.screenplay_parser import parse_screenplay, screenplay_to_import_data
from core.schemas.scene import SceneTimeOfDay, SceneMood, SceneLighting

router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"


def _project_dir(project_id: str) -> Path:
    d = VAULT_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _scenes_index(project_id: str) -> Path:
    return _project_dir(project_id) / "scenes.json"


def _load_scenes(project_id: str) -> List[dict]:
    idx = _scenes_index(project_id)
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _load_scenes_readonly(project_id: str) -> List[dict]:
    index_path = VAULT_DIR / project_id / "scenes.json"
    if index_path.exists():
        with open(index_path, "r") as f:
            return json.load(f)
    return []


def _save_scenes(project_id: str, scenes: List[dict]):
    with open(_scenes_index(project_id), "w") as f:
        json.dump(scenes, f, indent=2, default=str)


# Valid enum values for mapping
_TOD_VALUES = {e.value for e in SceneTimeOfDay}
_MOOD_VALUES = {e.value for e in SceneMood}
_LIGHTING_VALUES = {e.value for e in SceneLighting}


class ScreenplayImportPreview(BaseModel):
    """Preview of parsed screenplay before confirming import."""
    title: str = ""
    author: str = ""
    scene_count: int = 0
    shot_count: int = 0
    scenes: List[Dict[str, Any]] = Field(default_factory=list)
    shots: List[Dict[str, Any]] = Field(default_factory=list)
    characters: List[str] = Field(default_factory=list)
    locations: List[str] = Field(default_factory=list)
    already_imported: bool = False
    existing_scene_count: int = 0


class ScreenplayImportRequest(BaseModel):
    """Request to import a parsed screenplay into a project."""
    project_id: str = Field(default="default")
    text: str = Field(..., description="Screenplay text (Fountain or Final Draft .fdx)")
    dry_run: bool = Field(default=False, description="If True, return preview without creating anything")
    allow_duplicate: bool = Field(default=False, description="Allow importing an exact screenplay copy already in this project")
    filename: Optional[str] = Field(default=None, description="Original filename; used to detect .fdx format")
    create_character_assets: bool = Field(default=False, description="Create missing draft character assets from dialogue cues")
    create_location_assets: bool = Field(default=False, description="Create missing draft location assets from scene headings")


class ScreenplayImportResult(BaseModel):
    status: str = "ok"
    project_id: str = "default"
    scenes_created: int = 0
    shots_created: int = 0
    character_assets_created: int = 0
    location_assets_created: int = 0
    location_scenes_linked: int = 0
    location_links_ambiguous: int = 0
    existing_scene_count: int = 0
    scene_ids: List[str] = Field(default_factory=list)
    shot_ids: List[str] = Field(default_factory=list)
    preview: Optional[ScreenplayImportPreview] = None


def _screenplay_source_hash(text: str) -> str:
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n")).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _find_existing_screenplay_scenes(scenes: List[dict], data: dict, source_hash: str) -> List[dict]:
    tagged = [scene for scene in scenes if scene.get("screenplay_source_hash") == source_hash]
    if tagged:
        return tagged

    incoming_scenes = data.get("scenes", [])
    if not incoming_scenes:
        return []
    incoming_breakdowns = [[] for _ in incoming_scenes]
    for shot in data.get("shots", []):
        scene_index = shot.get("scene_index")
        if isinstance(scene_index, int) and 0 <= scene_index < len(incoming_breakdowns):
            incoming_breakdowns[scene_index].append(shot)

    def normalize_label(value: Any) -> str:
        return " ".join(str(value or "").split()).casefold()

    scene_count = len(incoming_scenes)
    for start in range(len(scenes) - scene_count + 1):
        candidate_scenes = scenes[start:start + scene_count]
        matches = True
        for index, (candidate, incoming) in enumerate(zip(candidate_scenes, incoming_scenes)):
            if (candidate.get("screenplay_source_hash") is not None
                    or normalize_label(candidate.get("name")) != normalize_label(incoming.get("name"))
                    or normalize_label(candidate.get("screenplay_location")) != normalize_label(incoming.get("location"))
                    or candidate.get("script_breakdown", []) != incoming_breakdowns[index]):
                matches = False
                break
        if matches:
            return candidate_scenes
    return []


def _screenplay_preview(data: dict, matching_scenes: List[dict]) -> "ScreenplayImportPreview":
    return ScreenplayImportPreview(
        title=data["title"],
        author=data["author"],
        scene_count=len(data["scenes"]),
        shot_count=len(data["shots"]),
        scenes=data["scenes"],
        shots=data["shots"],
        characters=data["characters"],
        locations=data["locations"],
        already_imported=bool(matching_scenes),
        existing_scene_count=len(matching_scenes),
    )


def _safe_enum(value: str, valid: set, default: str) -> str:
    """Return value if it's in the valid set, else default."""
    if value and value in valid:
        return value
    return default


def _create_draft_assets(project_id: str, asset_type: str, names: List[str]) -> int:
    """Create missing draft character or location cards from a screenplay."""
    project_dir = VAULT_DIR / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    index_path = project_dir / "assets.json"
    if index_path.exists():
        with open(index_path, "r") as f:
            assets = json.load(f)
    else:
        assets = []

    existing_names = {
        " ".join(str(asset.get("name", "")).split()).casefold()
        for asset in assets
        if asset.get("type") == asset_type
    }
    created = []
    for name in names:
        clean_name = " ".join(name.split()).strip()
        normalized_name = clean_name.casefold()
        if not clean_name or normalized_name in existing_names:
            continue
        now = datetime.utcnow().isoformat()
        description = (
            "Draft character card created from a screenplay dialogue cue. Add character traits and references before generation."
            if asset_type == "character"
            else "Draft location card created from a screenplay scene heading. Add location details and a reference image before generation."
        )
        created.append({
            "id": str(uuid.uuid4()),
            "project_id": project_id,
            "type": asset_type,
            "name": clean_name,
            "version": 1,
            "status": "draft",
            "primary_image": None,
            "thumbnail": None,
            "folder_path": None,
            "tags": ["screenplay-import"],
            "description": description,
            "character_data": None,
            "location_data": None,
            "created_at": now,
            "updated_at": now,
        })
        existing_names.add(normalized_name)

    if created:
        assets.extend(created)
        with open(index_path, "w") as f:
            json.dump(assets, f, indent=2, default=str)
    return len(created)


def _normalize_asset_name(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _link_screenplay_locations(project_id: str, scenes: List[dict]) -> tuple[int, int]:
    """Set an imported scene's default location when its heading has one exact, unambiguous asset match."""
    assets_path = VAULT_DIR / project_id / "assets.json"
    if not assets_path.exists():
        return 0, 0
    with open(assets_path, "r") as f:
        assets = json.load(f)

    locations: Dict[str, dict] = {}
    ambiguous_names = set()
    for asset in assets:
        if asset.get("type") != "location" or not asset.get("id"):
            continue
        key = _normalize_asset_name(asset.get("name"))
        if not key:
            continue
        if key in locations:
            ambiguous_names.add(key)
            locations.pop(key, None)
        elif key not in ambiguous_names:
            locations[key] = asset

    linked = 0
    ambiguous = 0
    for scene in scenes:
        key = _normalize_asset_name(scene.get("screenplay_location"))
        if not key:
            continue
        if key in ambiguous_names:
            ambiguous += 1
            continue
        asset = locations.get(key)
        if not asset:
            continue
        defaults = scene.setdefault("defaults", {})
        if defaults.get("location_id"):
            continue
        defaults["location_id"] = asset["id"]
        linked += 1
    return linked, ambiguous


@router.post("/preview", response_model=ScreenplayImportPreview)
async def preview_screenplay(req: ScreenplayImportRequest):
    """Parse a screenplay (Fountain or Final Draft .fdx) and return a preview without creating anything."""
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Screenplay text is empty")

    parsed = parse_screenplay(req.text, req.filename)
    data = screenplay_to_import_data(parsed)
    source_hash = _screenplay_source_hash(req.text)
    matching_scenes = _find_existing_screenplay_scenes(
        _load_scenes_readonly(req.project_id), data, source_hash
    )
    return _screenplay_preview(data, matching_scenes)


@router.post("/import", response_model=ScreenplayImportResult)
async def import_screenplay(req: ScreenplayImportRequest):
    """Import a screenplay (Fountain or Final Draft .fdx) into a project, creating scenes only.

    The parsed shot breakdown is stored on each scene as ``script_breakdown``
    so the user can pull shots into the storyboard on demand via
    ``POST /scenes/{project_id}/{scene_id}/generate-shots``. This keeps the
    storyboard clean until the user curates each scene.
    """
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Screenplay text is empty")

    parsed = parse_screenplay(req.text, req.filename)
    data = screenplay_to_import_data(parsed)

    if not data["scenes"]:
        raise HTTPException(status_code=400, detail="No scenes found in screenplay")

    source_hash = _screenplay_source_hash(req.text)
    scenes = _load_scenes_readonly(req.project_id)
    matching_scenes = _find_existing_screenplay_scenes(scenes, data, source_hash)

    if req.dry_run:
        return ScreenplayImportResult(
            status="preview",
            project_id=req.project_id,
            preview=_screenplay_preview(data, matching_scenes),
        )

    if matching_scenes and not req.allow_duplicate:
        return ScreenplayImportResult(
            status="already_imported",
            project_id=req.project_id,
            existing_scene_count=len(matching_scenes),
            scene_ids=[scene["id"] for scene in matching_scenes],
        )

    # New scenes are appended; existing project scenes remain intact.
    scene_ids: List[str] = []
    imported_scenes: List[dict] = []

    base_scene_order = len(scenes)

    for s_idx, scene_data in enumerate(data["scenes"]):
        scene_id = str(uuid.uuid4())
        now = datetime.utcnow().isoformat()

        tod = _safe_enum(scene_data.get("time_of_day", "day"), _TOD_VALUES, "day")
        mood = _safe_enum(scene_data.get("mood", "neutral"), _MOOD_VALUES, "neutral")
        lighting = _safe_enum(scene_data.get("lighting", "natural"), _LIGHTING_VALUES, "natural")

        # Parsed shot breakdown for this scene (consumed by generate-shots later)
        scene_shots = [s for s in data["shots"] if s["scene_index"] == s_idx]

        scene = {
            "id": scene_id,
            "project_id": req.project_id,
            "name": scene_data["name"],
            "description": scene_data.get("description", ""),
            "screenplay_location": scene_data.get("location", ""),
            "screenplay_source_hash": source_hash,
            "sequence_order": base_scene_order + s_idx,
            "time_of_day": tod,
            "mood": mood,
            "lighting": lighting,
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
            "shot_ids": [],
            # Parsed screenplay breakdown — kept until the user generates shots.
            "script_breakdown": scene_shots,
            "created_at": now,
            "updated_at": now,
        }
        scenes.append(scene)
        imported_scenes.append(scene)
        scene_ids.append(scene_id)

    character_assets_created = 0
    if req.create_character_assets:
        character_assets_created = _create_draft_assets(req.project_id, "character", data["characters"])

    location_assets_created = 0
    if req.create_location_assets:
        location_assets_created = _create_draft_assets(req.project_id, "location", data["locations"])

    location_scenes_linked, location_links_ambiguous = _link_screenplay_locations(
        req.project_id, imported_scenes
    )
    _save_scenes(req.project_id, scenes)

    return ScreenplayImportResult(
        status="ok",
        project_id=req.project_id,
        scenes_created=len(scene_ids),
        shots_created=0,
        character_assets_created=character_assets_created,
        location_assets_created=location_assets_created,
        location_scenes_linked=location_scenes_linked,
        location_links_ambiguous=location_links_ambiguous,
        scene_ids=scene_ids,
        shot_ids=[],
    )


@router.post("/upload", response_model=ScreenplayImportResult)
async def upload_screenplay(
    project_id: str = Form("default"),
    dry_run: bool = Form(False),
    allow_duplicate: bool = Form(False),
    file: UploadFile = File(...),
):
    """Upload a screenplay file (.fountain, .txt, .spmd, or .fdx) and import it."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    if not file.filename.endswith((".fountain", ".txt", ".spmd", ".fdx")):
        raise HTTPException(status_code=400, detail="File must be .fountain, .txt, .spmd, or .fdx format")

    content = await file.read()
    text = content.decode("utf-8", errors="replace")

    return await import_screenplay(ScreenplayImportRequest(
        project_id=project_id,
        text=text,
        dry_run=dry_run,
        allow_duplicate=allow_duplicate,
        filename=file.filename,
    ))
