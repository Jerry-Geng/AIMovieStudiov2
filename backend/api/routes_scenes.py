"""
Scene Routes - Scene management with defaults and shot lists.
"""

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.schemas.scene import Scene, SceneCreateRequest, SceneAssetRef
from core.schemas.shot import ShotType
from core.schemas.camera import CameraMovement
from core.logic.scene_recipe import build_scene_recipe_assets, sync_scene_recipe_into_shot
from core.logic.screenplay_assets import can_sync_screenplay_assets, sync_screenplay_assets

router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}


class ScriptBreakdownUpdateRequest(BaseModel):
    script_breakdown: List[Dict[str, Any]]


def _project_dir(project_id: str) -> Path:
    d = VAULT_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _move_with_collision(src: Path, dest_dir: Path) -> Path:
    """Move a file to dest_dir, renaming if there's a collision. Returns the destination path."""
    dest = dest_dir / src.name
    if dest.exists():
        stem = src.stem
        suffix = src.suffix
        counter = 1
        while dest.exists():
            dest = dest_dir / f"{stem}_{counter}{suffix}"
            counter += 1
    import shutil as _shutil
    _shutil.move(str(src), str(dest))
    return dest


def _preserve_videos_from_shot(project_id: str, shot_folder: Path) -> int:
    """Move video files from a shot folder to the vault's videos/ directory before deletion.

    Images and other files are left in the shot folder to be deleted with it.
    Returns the number of video files preserved.
    """
    if not shot_folder.exists() or not shot_folder.is_dir():
        return 0

    videos_dir = _project_dir(project_id) / "videos"
    videos_dir.mkdir(parents=True, exist_ok=True)

    preserved = 0
    for f in shot_folder.iterdir():
        if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS:
            try:
                dest = _move_with_collision(f, videos_dir)
                preserved += 1
                print(f"[scenes] preserved video: {f.name} -> videos/{dest.name}")
            except Exception as e:
                print(f"[scenes] failed to preserve video {f.name}: {e}")

    return preserved


def _scenes_index(project_id: str) -> Path:
    return _project_dir(project_id) / "scenes.json"


def _load_scenes(project_id: str) -> List[dict]:
    idx = _scenes_index(project_id)
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _save_scenes(project_id: str, scenes: List[dict]):
    with open(_scenes_index(project_id), "w") as f:
        json.dump(scenes, f, indent=2, default=str)


def _save_shots_file(project_id: str, shots: List[dict]):
    with open(_project_dir(project_id) / "shots.json", "w") as f:
        json.dump(shots, f, indent=2, default=str)


def _script_breakdown_shot_fields(item: dict, index: int) -> dict:
    name = str(item.get("name") or "").strip() or f"Shot {index + 1}"
    action_lines = item.get("action_lines") or []
    action = "\n".join(line for line in action_lines if line) if action_lines else (item.get("action") or "")
    raw_dialogue_blocks = item.get("dialogue_blocks") or []
    dialogue_blocks = [
        block for block in raw_dialogue_blocks
        if isinstance(block, dict)
        and (str(block.get("text") or "").strip() or str(block.get("parenthetical") or "").strip())
    ]
    if raw_dialogue_blocks:
        dialogue = "\n\n".join(
            f"{block.get('character', '')}\n({block['parenthetical']})\n{block.get('text', '')}"
            if block.get("parenthetical")
            else f"{block.get('character', '')}\n{block.get('text', '')}"
            for block in dialogue_blocks
        )
    else:
        dialogue = item.get("dialogue") or ""

    transition = item.get("transition")
    visual_direction = str(item.get("visual_direction") or "").strip()
    description = "\n\n".join(part for part in (
        action,
        dialogue,
        f"Transition: {transition}" if transition else "",
        f"Visual direction: {visual_direction}" if visual_direction else "",
    ) if part).strip() or item.get("description") or name
    shot_type = item.get("shot_type")
    valid_shot_types = {value.value for value in ShotType}
    if shot_type not in valid_shot_types:
        shot_type = ShotType.MEDIUM.value
    camera_movement = None
    if isinstance(item.get("camera_movement"), dict):
        try:
            camera_movement = CameraMovement.model_validate(item["camera_movement"]).model_dump(mode="json")
        except Exception:
            camera_movement = None
    duration_seconds = item.get("duration_seconds")
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not 1.0 <= duration_seconds <= 30.0
    ):
        duration_seconds = None
    else:
        duration_seconds = float(duration_seconds)
    return {
        "name": name,
        "shot_type": shot_type,
        "description": description,
        "camera_movement": camera_movement,
        "planned_video_duration_seconds": duration_seconds,
    }


def _load_assets(project_id: str) -> List[dict]:
    idx = _project_dir(project_id) / "assets.json"
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _sync_scene_recipe_to_shots(project_id: str, scene: dict) -> int:
    """Apply the current scene recipe while retaining shot-level bindings."""
    shots_path = _project_dir(project_id) / "shots.json"
    if not shots_path.exists():
        return 0
    with open(shots_path, "r") as f:
        shots = json.load(f)

    recipe_assets = build_scene_recipe_assets(scene, _load_assets(project_id))
    updated_count = 0
    for shot in shots:
        if shot.get("scene_id") != scene.get("id"):
            continue
        before = json.dumps(
            {key: shot.get(key) for key in ("assets", "scene_asset_ids", "shot_asset_ids", "excluded_scene_asset_ids")},
            sort_keys=True,
            default=str,
        )
        sync_scene_recipe_into_shot(shot, recipe_assets)
        after = json.dumps(
            {key: shot.get(key) for key in ("assets", "scene_asset_ids", "shot_asset_ids", "excluded_scene_asset_ids")},
            sort_keys=True,
            default=str,
        )
        if before != after:
            shot["updated_at"] = datetime.utcnow().isoformat()
            updated_count += 1

    if updated_count:
        _save_shots_file(project_id, shots)
    return updated_count


@router.get("/{project_id}")
async def list_scenes(project_id: str):
    return _load_scenes(project_id)


# Registered at both "" and "/" so FastAPI never issues its slash-redirect.
# That redirect returns an absolute Location built from the host the backend
# was called on (http://localhost:8001/...). The browser is told to follow it
# directly, bypassing the Next.js proxy, which only resolves when the browser
# happens to be on the same machine as the backend.
@router.post("", include_in_schema=False)
@router.post("/")
async def create_scene(req: SceneCreateRequest):
    scene_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    scene = {
        "id": scene_id,
        "project_id": req.project_id,
        "name": req.name,
        "description": req.description,
        "sequence_order": len(_load_scenes(req.project_id)),
        "time_of_day": req.time_of_day.value,
        "mood": req.mood.value,
        "lighting": req.lighting.value,
        "defaults": req.defaults.model_dump(),
        "reference_assets": [a.model_dump() for a in req.reference_assets],
        "shot_ids": [],
        "created_at": now,
        "updated_at": now,
    }
    scenes = _load_scenes(req.project_id)
    scenes.append(scene)
    _save_scenes(req.project_id, scenes)
    return scene


@router.get("/{project_id}/{scene_id}")
async def get_scene(project_id: str, scene_id: str):
    for s in _load_scenes(project_id):
        if s["id"] == scene_id:
            return s
    raise HTTPException(status_code=404, detail="Scene not found")


@router.put("/{project_id}/{scene_id}/script-breakdown")
async def update_scene_script_breakdown(
    project_id: str, scene_id: str, req: ScriptBreakdownUpdateRequest
):
    scenes = _load_scenes(project_id)
    scene = next((item for item in scenes if item["id"] == scene_id), None)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")

    old_breakdown = scene.get("script_breakdown")
    if not isinstance(old_breakdown, list):
        raise HTTPException(status_code=400, detail="Scene has no imported screenplay breakdown")
    if len(req.script_breakdown) != len(old_breakdown):
        raise HTTPException(
            status_code=400,
            detail="The shot count cannot change while editing this breakdown; edit existing shot entries only.",
        )

    new_breakdown = [dict(item) for item in req.script_breakdown]
    shots_path = _project_dir(project_id) / "shots.json"
    shots = []
    shots_synced = 0
    shot_overrides_preserved = 0
    shots_changed = False
    if shots_path.exists():
        with open(shots_path, "r") as f:
            shots = json.load(f)
        project_assets = _load_assets(project_id)
        recipe_assets = build_scene_recipe_assets(scene, project_assets)
        for shot in shots:
            if shot.get("scene_id") != scene_id:
                continue
            index = shot.get("script_breakdown_index")
            if not isinstance(index, int) or index < 0 or index >= len(old_breakdown):
                continue
            old_fields = _script_breakdown_shot_fields(old_breakdown[index], index)
            new_fields = _script_breakdown_shot_fields(new_breakdown[index], index)
            before = dict(shot)
            preserved_override = False
            for field in ("name", "shot_type", "description", "camera_movement", "planned_video_duration_seconds"):
                if old_fields[field] == new_fields[field]:
                    continue
                if shot.get(field) == old_fields[field]:
                    shot[field] = new_fields[field]
                else:
                    preserved_override = True
            if can_sync_screenplay_assets(shot):
                sync_screenplay_assets(shot, new_breakdown[index], scene, project_assets, recipe_assets)
            if shot != before:
                shot["updated_at"] = datetime.utcnow().isoformat()
                shots_synced += 1
                shots_changed = True
            if preserved_override:
                shot_overrides_preserved += 1

    scene_changed = new_breakdown != old_breakdown
    if scene_changed:
        scene["script_breakdown"] = new_breakdown
        scene["updated_at"] = datetime.utcnow().isoformat()
        _save_scenes(project_id, scenes)
    if shots_changed:
        _save_shots_file(project_id, shots)

    return {
        "status": "updated",
        "scene": scene,
        "shots_synced": shots_synced,
        "shot_overrides_preserved": shot_overrides_preserved,
    }


@router.put("/{project_id}/{scene_id}")
async def update_scene(project_id: str, scene_id: str, updates: dict):
    scenes = _load_scenes(project_id)
    for s in scenes:
        if s["id"] == scene_id:
            s.update(updates)
            s["updated_at"] = datetime.utcnow().isoformat()
            _save_scenes(project_id, scenes)
            if "reference_assets" in updates or "defaults" in updates:
                _sync_scene_recipe_to_shots(project_id, s)
            return s
    raise HTTPException(status_code=404, detail="Scene not found")


@router.delete("/{project_id}/all")
async def delete_all_scenes(project_id: str):
    """Delete every scene in a project along with all of their shots.

    Used to discard an entire imported screenplay (or any full scene set).
    Removes scene records, shot records, and each shot's on-disk folder
    (frames, angle images, video takes, audio). The project itself is kept.
    """
    import shutil

    scenes = _load_scenes(project_id)
    deleted_scene_count = len(scenes)

    shots_path = _project_dir(project_id) / "shots.json"
    deleted_shot_count = 0
    preserved_videos = 0
    if shots_path.exists():
        with open(shots_path, "r") as f:
            all_shots = json.load(f)
        deleted_shot_count = len(all_shots)

        # Preserve video files before deleting shot folders (images are deleted with the folder)
        shots_dir = _project_dir(project_id) / "shots"
        for shot in all_shots:
            shot_folder = shots_dir / shot["id"]
            if shot_folder.exists() and shot_folder.is_dir():
                try:
                    preserved_videos += _preserve_videos_from_shot(project_id, shot_folder)
                    shutil.rmtree(shot_folder)
                except Exception as e:
                    print(f"[scenes] failed to delete shot folder {shot_folder}: {e}")

        _save_shots_file(project_id, [])

    _save_scenes(project_id, [])
    print(f"[scenes] bulk-deleted {deleted_scene_count} scene(s) and {deleted_shot_count} shot(s) from project '{project_id}' (preserved {preserved_videos} video(s))")

    return {
        "status": "deleted_all",
        "project_id": project_id,
        "scenes_deleted": deleted_scene_count,
        "shots_deleted": deleted_shot_count,
    }


@router.delete("/{project_id}/{scene_id}")
async def delete_scene(project_id: str, scene_id: str):
    scenes = _load_scenes(project_id)
    scene = next((s for s in scenes if s["id"] == scene_id), None)
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    filtered = [s for s in scenes if s["id"] != scene_id]
    _save_scenes(project_id, filtered)

    # Delete all shots belonging to this scene + their files on disk
    import shutil
    shots_path = _project_dir(project_id) / "shots.json"
    if shots_path.exists():
        with open(shots_path, "r") as f:
            all_shots = json.load(f)
        scene_shots = [s for s in all_shots if s.get("scene_id") == scene_id]
        remaining_shots = [s for s in all_shots if s.get("scene_id") != scene_id]
        _save_shots_file(project_id, remaining_shots)

        # Preserve video files before deleting shot folders (images are deleted with the folder)
        shots_dir = _project_dir(project_id) / "shots"
        preserved_videos = 0
        for shot in scene_shots:
            shot_id = shot["id"]
            shot_folder = shots_dir / shot_id
            if shot_folder.exists() and shot_folder.is_dir():
                try:
                    preserved_videos += _preserve_videos_from_shot(project_id, shot_folder)
                    shutil.rmtree(shot_folder)
                    print(f"[scenes] deleted shot folder: {shot_folder}")
                except Exception as e:
                    print(f"[scenes] failed to delete shot folder {shot_folder}: {e}")

        print(f"[scenes] deleted {len(scene_shots)} shot(s) from scene '{scene.get('name', scene_id)}' (preserved {preserved_videos} video(s))")

    return {"status": "deleted", "id": scene_id}


@router.post("/{project_id}/{scene_id}/reference-assets")
async def add_reference_asset(project_id: str, scene_id: str, asset: SceneAssetRef):
    """Add a reference asset to the scene recipe."""
    scenes = _load_scenes(project_id)
    for s in scenes:
        if s["id"] == scene_id:
            ref_assets = s.get("reference_assets", [])
            if not any(a["asset_id"] == asset.asset_id for a in ref_assets):
                ref_assets.append(asset.model_dump())
                s["reference_assets"] = ref_assets
                s["updated_at"] = datetime.utcnow().isoformat()
                _save_scenes(project_id, scenes)
            _sync_scene_recipe_to_shots(project_id, s)
            return s
    raise HTTPException(status_code=404, detail="Scene not found")


@router.delete("/{project_id}/{scene_id}/reference-assets/{asset_id}")
async def remove_reference_asset(project_id: str, scene_id: str, asset_id: str):
    """Remove a reference asset from the scene recipe."""
    scenes = _load_scenes(project_id)
    for s in scenes:
        if s["id"] == scene_id:
            s["reference_assets"] = [a for a in s.get("reference_assets", []) if a["asset_id"] != asset_id]
            s["updated_at"] = datetime.utcnow().isoformat()
            _save_scenes(project_id, scenes)
            _sync_scene_recipe_to_shots(project_id, s)
            return s
    raise HTTPException(status_code=404, detail="Scene not found")


@router.put("/{project_id}/{scene_id}/reference-assets/{asset_id}/retention")
async def update_reference_asset_retention(project_id: str, scene_id: str, asset_id: str, body: dict):
    """Update the retention level of a recipe asset."""
    retention = body.get("retention", "fully_preserved")
    valid = {"fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"}
    if retention not in valid:
        raise HTTPException(status_code=400, detail=f"Invalid retention level: {retention}")
    scenes = _load_scenes(project_id)
    for s in scenes:
        if s["id"] == scene_id:
            for a in s.get("reference_assets", []):
                if a["asset_id"] == asset_id:
                    a["retention"] = retention
                    s["updated_at"] = datetime.utcnow().isoformat()
                    _save_scenes(project_id, scenes)
                    _sync_scene_recipe_to_shots(project_id, s)
                    return s
            raise HTTPException(status_code=404, detail="Asset not found in recipe")
    raise HTTPException(status_code=404, detail="Scene not found")


@router.post("/{project_id}/{scene_id}/sync-recipe")
async def sync_recipe_to_shots(project_id: str, scene_id: str):
    """Reapply scene references without dropping shot-specific references."""
    scenes = _load_scenes(project_id)
    scene = next((s for s in scenes if s["id"] == scene_id), None)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found")

    recipe_assets = build_scene_recipe_assets(scene, _load_assets(project_id))
    updated_count = _sync_scene_recipe_to_shots(project_id, scene)
    return {
        "status": "synced",
        "scene_id": scene_id,
        "shots_synced": updated_count,
        "recipe_asset_count": len(recipe_assets),
    }
