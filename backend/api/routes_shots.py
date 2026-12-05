"""
Shot Routes - Shot CRUD, frame generation, camera direction, video generation.

Shots are the core unit of the storyboard. Each shot stores its full
generation recipe for reproducibility.
"""

import asyncio
import hashlib
import json
import os
import uuid
import random
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional, Dict
from datetime import datetime

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from core.schemas.shot import (
    Shot, ShotCreateRequest, ShotType, ShotStatus,
    ShotAssetRef, GenerationRecipe, ShotFrameGenerateRequest,
    ShotPrimaryImagePinRequest,
    ShotVariationRequest, ShotVideoGenerateRequest, RetentionLevel,
    LongTakeRequest, TargetedEditRequest,
)
from core.schemas.camera import (
    CameraParams, CameraMovement, CameraAnglePreset,
    MultiAngleRequest, QWEN_MULTIANGLE_PROMPTS,
    angles_to_sks_prompt,
)
from core.drivers import get_image_driver, get_video_driver
from core.drivers.base import VideoGenerationRequest, VideoGenerationMode, AspectRatio, GenerationStatus
from core.logic.prompt_builder import build_prompt, parse_dialogue_tags, build_qwen_reference_prompt, character_name_matches
from core.logic.scene_recipe import build_scene_recipe_assets, sync_scene_recipe_into_shot
from core.logic.screenplay_assets import can_sync_screenplay_assets, sync_screenplay_assets
from core.logic.asset_primary_versions import primary_image_versions, project_primary_image_path
from core.logic.shot_asset_references import shot_asset_reference_image
from core.logic.video_take_recipe import restore_draft_request
from core.logic.job_ledger import read_job, upsert_job
from core.logic.resource_estimates import (
    ResourceEstimate,
    attach_estimate_metadata,
    driver_estimate_options,
    estimate_resource,
    now_iso,
)
from core.security import redact_sensitive

router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"


def _project_dir(project_id: str) -> Path:
    d = VAULT_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _shots_index(project_id: str) -> Path:
    return _project_dir(project_id) / "shots.json"


def _load_shots(project_id: str) -> List[dict]:
    idx = _shots_index(project_id)
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _save_shots(project_id: str, shots: List[dict]):
    with open(_shots_index(project_id), "w") as f:
        json.dump(redact_sensitive(shots), f, indent=2, default=str)


def _find_shot(project_id: str, shot_id: str) -> Optional[dict]:
    for s in _load_shots(project_id):
        if s["id"] == shot_id:
            return s
    return None


def _find_shot_global(shot_id: str) -> tuple[Optional[dict], Optional[str]]:
    """Search all project directories for a shot by ID.
    Returns (shot_dict, project_id) or (None, None) if not found.
    """
    if not VAULT_DIR.exists():
        return None, None
    for project_dir in VAULT_DIR.iterdir():
        if not project_dir.is_dir():
            continue
        shots_idx = project_dir / "shots.json"
        if not shots_idx.exists():
            continue
        try:
            with open(shots_idx, "r") as f:
                shots = json.load(f)
            for s in shots:
                if s.get("id") == shot_id:
                    return s, project_dir.name
        except (json.JSONDecodeError, KeyError):
            continue
    return None, None


def _shot_dir(project_id: str, shot_id: str) -> Path:
    d = _project_dir(project_id) / "shots" / shot_id
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _download_image_to_vault(project_id: str, shot_id: str, image_url: str, prefix: str = "frame") -> str:
    """Download a generated image URL to the Vault and return the local served path."""
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(image_url)
            if resp.status_code != 200:
                return image_url  # Fallback to remote URL
            image_bytes = resp.content
    except Exception:
        return image_url  # Fallback to remote URL

    content_type = resp.headers.get("content-type", "")
    if "png" in content_type:
        ext = ".png"
    elif "webp" in content_type:
        ext = ".webp"
    elif "jpeg" in content_type or "jpg" in content_type:
        ext = ".jpg"
    else:
        ext = ".png"

    shot_folder = _shot_dir(project_id, shot_id)
    filename = f"{prefix}{ext}"
    filepath = shot_folder / filename
    await asyncio.to_thread(filepath.write_bytes, image_bytes)

    return f"/assets/{project_id}/shots/{shot_id}/{filename}"


def _load_scenes(project_id: str) -> List[dict]:
    idx = _project_dir(project_id) / "scenes.json"
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _save_scenes(project_id: str, scenes: List[dict]):
    idx = _project_dir(project_id) / "scenes.json"
    with open(idx, "w") as f:
        json.dump(scenes, f, indent=2, default=str)


# Serialize read-modify-write cycles on the vault's JSON files. Handlers run
# concurrently on one event loop; a load → mutate → save section that awaits
# in the middle (e.g. ffmpeg frame extraction off-thread) could otherwise be
# interleaved by another writer and lose updates. Re-entrant per task so a
# locked section can call helpers that also lock.
_vault_lock = asyncio.Lock()
_vault_lock_depth: Dict[object, int] = {}


@asynccontextmanager
async def _vault_write_lock():
    task = asyncio.current_task()
    if _vault_lock_depth.get(task):
        _vault_lock_depth[task] += 1
        try:
            yield
        finally:
            _vault_lock_depth[task] -= 1
        return
    async with _vault_lock:
        _vault_lock_depth[task] = 1
        try:
            yield
        finally:
            _vault_lock_depth.pop(task, None)


def _build_scene_context_prefix(shot: dict, scene_obj: dict, prompt: str) -> str:
    """Build a scene context prompt prefix for visual identity continuity.

    Prepends scene description, time of day, mood, lighting, and character
    names to the prompt so all shots in the same scene share visual identity
    even if the user's prompt is brief. Returns the original prompt unchanged
    if no context applies.
    """
    context_parts = []
    scene_desc = scene_obj.get("description", "")
    if scene_desc:
        context_parts.append(scene_desc)
    tod = scene_obj.get("time_of_day", "")
    if tod:
        tod_labels = {
            "dawn": "dawn light", "morning": "morning light", "day": "daytime",
            "golden_hour": "golden hour", "dusk": "dusk", "night": "nighttime",
            "interior": "interior setting",
        }
        tod_label = tod_labels.get(tod, tod.replace("_", " "))
        if tod_label not in prompt.lower():
            context_parts.append(tod_label)
    mood = scene_obj.get("mood", "")
    if mood and mood != "neutral":
        mood_labels = {
            "tense": "tense atmosphere", "joyful": "joyful atmosphere",
            "melancholic": "melancholic atmosphere", "mysterious": "mysterious atmosphere",
            "action": "high energy", "romantic": "romantic atmosphere",
            "horror": "dark horror atmosphere",
        }
        mood_label = mood_labels.get(mood, f"{mood} mood")
        if mood_label not in prompt.lower():
            context_parts.append(mood_label)
    lighting = scene_obj.get("lighting", "")
    if lighting and lighting != "natural":
        lighting_labels = {
            "low_key": "low-key lighting", "high_key": "high-key lighting",
            "rembrandt": "Rembrandt lighting", "split": "split lighting",
            "backlit": "backlit lighting", "practical": "practical lighting",
            "chiaroscuro": "chiaroscuro lighting", "golden_hour": "golden hour lighting",
            "blue_hour": "blue hour lighting", "neon": "neon lighting",
            "moonlight": "moonlight",
        }
        light_label = lighting_labels.get(lighting, lighting.replace("_", " "))
        if light_label not in prompt.lower():
            context_parts.append(light_label)
    for a in shot.get("assets", []):
        role = a.get("asset_type", a.get("role", ""))
        name = a.get("asset_name", "")
        if role == "character" and name and name.lower() not in prompt.lower():
            context_parts.append(f"featuring {name}")
    if context_parts:
        prefix = ", ".join(context_parts)
        return f"{prefix}. {prompt}"
    return prompt


def _load_assets(project_id: str) -> List[dict]:
    idx = _project_dir(project_id) / "assets.json"
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


@router.get("/{project_id}")
async def list_shots(project_id: str, scene_id: Optional[str] = None):
    shots = _load_shots(project_id)
    if scene_id:
        shots = [s for s in shots if s.get("scene_id") == scene_id]
    return shots


# Registered at both "" and "/" so FastAPI never issues its slash-redirect.
# That redirect returns an absolute Location built from the host the backend
# was called on (http://localhost:8001/...). The browser is told to follow it
# directly, bypassing the Next.js proxy, which only resolves when the browser
# happens to be on the same machine as the backend.
@router.post("", include_in_schema=False)
@router.post("/")
async def create_shot(req: ShotCreateRequest):
    shot_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()

    scenes = _load_scenes(req.project_id) if req.scene_id else []
    scene = next((item for item in scenes if item["id"] == req.scene_id), None)
    project_assets = _load_assets(req.project_id) if scene else []
    recipe_assets = build_scene_recipe_assets(scene, project_assets) if scene else []
    breakdown = (scene or {}).get("script_breakdown") or []

    shot = {
        "id": shot_id,
        "project_id": req.project_id,
        "scene_id": req.scene_id,
        "name": req.name,
        "shot_type": req.shot_type.value,
        "status": ShotStatus.DRAFT.value,
        "description": req.description,
        "notes": req.notes,
        "script_breakdown_index": req.script_breakdown_index,
        "hidden": req.hidden,
        "sequence_order": len(_load_shots(req.project_id)),
        "assets": [asset.model_dump(exclude={"primary_image_pin"}) for asset in req.assets],
        "scene_asset_ids": [],
        "shot_asset_ids": list(dict.fromkeys(asset.asset_id for asset in req.assets)),
        "excluded_scene_asset_ids": [],
        "frame_image_path": None,
        "angle_images": {},
        "video_clip_path": None,
        "video_takes": [],
        "audio_clip_path": None,
        "last_frame_path": None,
        "camera_params": None,
        "camera_movement": req.camera_movement.model_dump(mode="json") if req.camera_movement else None,
        "planned_video_duration_seconds": req.planned_video_duration_seconds,
        "generation_recipe": None,
        "created_at": now,
        "updated_at": now,
    }
    index = req.script_breakdown_index
    if scene and index is not None and index < len(breakdown) and can_sync_screenplay_assets(shot):
        sync_screenplay_assets(shot, breakdown[index], scene, project_assets, recipe_assets)
    else:
        sync_scene_recipe_into_shot(shot, recipe_assets)
    shots = _load_shots(req.project_id)
    shots.append(shot)
    _save_shots(req.project_id, shots)
    return shot


@router.post("/{project_id}/{shot_id}/sync-screenplay-assets")
async def sync_shot_screenplay_assets(project_id: str, shot_id: str, scene_id: str, index: int):
    """Sync an existing draft to its current server-side plan entry."""
    shots = _load_shots(project_id)
    shot = next((item for item in shots if item["id"] == shot_id), None)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    if shot.get("scene_id") != scene_id:
        raise HTTPException(status_code=409, detail="Shot has moved to another scene")
    if not can_sync_screenplay_assets(shot):
        return {"linked": 0, "removed": 0}
    old_index = shot.get("script_breakdown_index")
    if old_index is not None and old_index != index:
        raise HTTPException(status_code=409, detail="Shot belongs to a different storyboard entry")
    scene = next((item for item in _load_scenes(project_id) if item["id"] == scene_id), None)
    breakdown = (scene or {}).get("script_breakdown") or []
    if not scene or not 0 <= index < len(breakdown):
        raise HTTPException(status_code=404, detail="Storyboard entry not found")

    before = dict(shot)
    project_assets = _load_assets(project_id)
    shot["script_breakdown_index"] = index
    sync_screenplay_assets(
        shot, breakdown[index], scene, project_assets, build_scene_recipe_assets(scene, project_assets),
    )
    if shot != before:
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)
    old_refs = {item["asset_id"]: item for item in (before.get("assets") or []) if item.get("asset_id")}
    new_refs = {item["asset_id"]: item for item in shot.get("assets", []) if item.get("asset_id")}
    return {
        "linked": sum(old_refs.get(asset_id) != item for asset_id, item in new_refs.items()),
        "removed": len(old_refs.keys() - new_refs.keys()),
    }


# =============================================================================
# Shot Frame Generation (must be before /{project_id}/{shot_id} routes)
# =============================================================================

def _required_asset_reference(binding: dict, record: Optional[dict], project_id: Optional[str]) -> Optional[str]:
    image = shot_asset_reference_image(binding, record)
    if binding.get("primary_image_pin") and (
        not image or (project_id and project_primary_image_path(VAULT_DIR, project_id, image) is None)
    ):
        label = binding.get("asset_name") or binding.get("asset_id")
        raise HTTPException(status_code=409, detail=f"Pinned primary image for '{label}' is missing")
    return image


def _shot_reference_paths(
    shot_assets: List[dict], asset_map: dict, continuity_paths: List[str],
    establishing_frame: Optional[str], explicit_paths: Optional[List[str]], model_id: str,
    reference_limit: Optional[int] = None,
    project_id: Optional[str] = None,
) -> List[str]:
    required = [establishing_frame] if establishing_frame else []
    for asset in sorted(shot_assets, key=lambda a: a.get("role", a.get("asset_type")) != "location"):
        image = _required_asset_reference(asset, asset_map.get(asset.get("asset_id")), project_id)
        if not image:
            raise HTTPException(status_code=400, detail=f"Recipe asset '{asset.get('asset_name') or asset.get('asset_id')}' has no reference image. Assign an image or remove it from the shot.")
        if image not in required:
            required.append(image)
    for image in explicit_paths or []:
        if image and image not in required:
            required.append(image)
    limit = reference_limit if reference_limit is not None else (3 if model_id == "qwen_image_edit" else None)
    if limit is not None and len(required) > limit:
        model_name = "Qwen Image Edit" if model_id == "qwen_image_edit" else model_id
        raise HTTPException(
            status_code=400,
            detail=f"{model_name} supports {limit} reference images, but this shot needs {len(required)} "
            "including recipe assets, linked images, and the establishing frame. "
            "Reduce the shot's assets or linked images before generating; no recipe images were dropped.",
        )
    for image in continuity_paths:
        if image not in required and (limit is None or len(required) < limit):
            required.append(image)
    return required


@router.post("/frame")
async def generate_shot_frame(req: ShotFrameGenerateRequest):
    """Generate a storyboard frame for a shot using the selected image driver."""
    driver = get_image_driver(req.model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown model: {req.model_id}")

    # Look up the shot to get asset metadata (types and names)
    shot, shot_project_id = _find_shot_global(req.shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    shot_assets = shot.get("assets", [])
    targeted_edit = req.edit_scope is not None
    targeted_source_version: Optional[int] = None
    edit_instruction = ""

    # Load full asset records early (needed for scene context and asset descriptions)
    all_assets = _load_assets(shot_project_id) if shot else []
    asset_map = {a["id"]: a for a in all_assets}

    # Look up scene for lighting/mood/time_of_day context and establishing frame
    scene_context = ""
    establishing_frame = None
    scene_obj = None
    if shot and shot.get("scene_id") and not targeted_edit:
        scenes = _load_scenes(shot_project_id)
        scene_obj = next((s for s in scenes if s["id"] == shot["scene_id"]), None)
        if scene_obj:
            parts = []
            # Include scene description for narrative context
            scene_desc = scene_obj.get("description", "")
            if scene_desc:
                parts.append(scene_desc)
            # Include location description (not auto-generated name) for environment context
            for ref in scene_obj.get("reference_assets", []):
                if ref.get("asset_type") == "location":
                    # Look up full asset to get description (name is often auto-generated)
                    loc_asset = next((a for a in all_assets if a["id"] == ref.get("asset_id")), None)
                    loc_desc = (loc_asset or {}).get("description", "")
                    loc_name = (loc_asset or {}).get("name", "")
                    # Strip style keywords that got saved as part of the description
                    # (e.g. "Photoreal, realistic, circus tent." -> "circus tent")
                    style_keywords = [
                        "photoreal", "photorealistic", "realistic", "8k", "4k",
                        "high quality", "detailed", "cinematic", "hyperrealistic",
                        "ultra realistic", "real", "photo", "photography",
                    ]
                    if loc_desc:
                        desc_words = loc_desc.replace(".", "").split(",")
                        cleaned = [w.strip() for w in desc_words if w.strip().lower() not in style_keywords]
                        loc_desc = ", ".join(cleaned) if cleaned else loc_desc
                    # Prefer description if name looks auto-generated
                    if loc_desc and ("generated" in loc_name.lower() or not loc_name):
                        parts.append(f"at {loc_desc}")
                    elif loc_name and "generated" not in loc_name.lower():
                        parts.append(f"at {loc_name}")
                    elif loc_desc:
                        parts.append(f"at {loc_desc}")
                    break
            # Always include time of day — even "day" provides useful context
            tod = scene_obj.get("time_of_day", "")
            if tod:
                tod_labels = {
                    "dawn": "dawn light, first light of day",
                    "morning": "morning light, bright clear daylight",
                    "day": "daytime, bright daylight",
                    "golden_hour": "golden hour, warm directional sunlight",
                    "dusk": "dusk, fading light",
                    "night": "nighttime, darkness",
                    "interior": "interior setting",
                }
                parts.append(tod_labels.get(tod, tod.replace("_", " ")))
            # Always include mood with professional cinematography adjective
            mood = scene_obj.get("mood", "")
            if mood:
                mood_labels = {
                    "neutral": "balanced composition",
                    "tense": "tense atmosphere",
                    "joyful": "joyful atmosphere, warm tones",
                    "melancholic": "melancholic atmosphere, muted tones",
                    "mysterious": "mysterious atmosphere, shadows and fog",
                    "action": "high energy action, dynamic composition",
                    "romantic": "romantic atmosphere, soft focus",
                    "horror": "dread and horror, dark shadows",
                }
                parts.append(mood_labels.get(mood, f"{mood} mood"))
            lighting = scene_obj.get("lighting", "")
            if lighting and lighting != "natural":
                lighting_labels = {
                    "low_key": "low-key lighting",
                    "high_key": "high-key lighting",
                    "rembrandt": "Rembrandt lighting",
                    "split": "split lighting",
                    "backlit": "backlit lighting",
                    "practical": "practical lighting",
                    "chiaroscuro": "chiaroscuro lighting",
                    "golden_hour": "golden hour lighting",
                    "blue_hour": "blue hour lighting",
                    "neon": "neon lighting",
                    "moonlight": "moonlight lighting",
                }
                parts.append(lighting_labels.get(lighting, lighting.replace("_", " ")))
            if parts:
                scene_context = ", ".join(parts)
            establishing_frame = scene_obj.get("establishing_frame_path")
            if establishing_frame:
                print(f"[routes_shots] scene has establishing frame: {establishing_frame}")

    if targeted_edit:
        source_frame_path = req.source_frame_path or shot.get("frame_image_path")
        if not source_frame_path:
            raise HTTPException(status_code=400, detail="Targeted edit requires the shot to have a source frame")
        recipe_params = (shot.get("generation_recipe") or {}).get("params") or {}
        stored_frame_version = shot.get("frame_revision") or recipe_params.get("frame_revision") or 1
        try:
            targeted_source_version = req.source_frame_version or int(stored_frame_version)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="Shot frame revision is invalid; regenerate the source frame first") from exc
        establishing_frame = source_frame_path

        target_binding = None
        if req.target_asset_id:
            target_binding = next((item for item in shot_assets if item.get("asset_id") == req.target_asset_id), None)
            if not target_binding:
                raise HTTPException(status_code=400, detail="Target asset is not bound to this shot")
            target_name = req.target_asset_name or target_binding.get("asset_name") or req.target_asset_id
            edit_instruction = f"Only modify {target_name}; preserve every other person, clothing, background, camera composition, lighting and identity exactly"
        elif req.edit_scope in {"character", "expression", "wardrobe"}:
            raise HTTPException(status_code=400, detail=f"{req.edit_scope} edit requires a target asset")
        else:
            edit_instruction = "Only modify the requested region; preserve every other visible detail exactly"

        if req.edit_scope == "region":
            required_region_keys = {"x", "y", "width", "height"}
            if not req.edit_region or not required_region_keys.issubset(req.edit_region):
                raise HTTPException(status_code=400, detail="Region edit requires normalized x, y, width and height")
            if any(value < 0 or value > 1 for value in req.edit_region.values()):
                raise HTTPException(status_code=400, detail="Region coordinates must be normalized to 0..1")
            edit_instruction += f" inside normalized region {req.edit_region}"

        # The source frame is the identity anchor.  A targeted subject edit
        # receives only that subject's bound asset as the additional visual
        # reference, preventing unrelated cast members from competing with it.
        shot_assets = [target_binding] if target_binding else []

    # Separate assets by role for multi-reference workflow
    print(f"[routes_shots] shot_assets={len(shot_assets)}, scene_id={shot.get('scene_id') if shot else 'none'}")

    # Detect if the user's prompt focuses on a specific character by name.
    # If so, only include that character's reference image and enrichment text.
    user_prompt_lower = req.prompt.lower().strip()
    focused_character_names = []

    location_image = None
    character_images = []
    other_images = []
    # First pass: collect character names to check for focus
    for a in shot_assets:
        role = a.get("role", a.get("asset_type", ""))
        if role != "character":
            continue
        name = a.get("asset_name", "")
        asset_id = a.get("asset_id", "")
        full_asset = asset_map.get(asset_id, {})
        desc = full_asset.get("description", "")
        display_name = name
        if name and "generated" in name.lower():
            display_name = desc if desc else name
        if character_name_matches(display_name, user_prompt_lower):
            focused_character_names.append(display_name)

    if focused_character_names and establishing_frame:
        print(f"[routes_shots] named characters: {focused_character_names}")

    # Second pass: separate assets by role for multi-reference workflow.
    # Prompt enrichments are built by build_prompt() — this pass only
    # collects reference images and filters characters by focus.
    for a in shot_assets:
        role = a.get("role", a.get("asset_type", ""))
        name = a.get("asset_name", "")
        asset_id = a.get("asset_id", "")
        retention = a.get("retention", "fully_preserved")
        full_asset = asset_map.get(asset_id, {})
        desc = full_asset.get("description", "")
        img = shot_asset_reference_image(a, full_asset)
        if role == "location" and img:
            location_image = img
        elif role == "character":
            display_name = name
            if name and "generated" in name.lower():
                display_name = desc if desc else name
            # Skip non-focused characters when a focus is detected (subsequent shots only)
            if focused_character_names and establishing_frame and display_name not in focused_character_names:
                print(f"[routes_shots] skipping character '{display_name}' (not focused)")
                continue
            if img:
                character_images.append(img)
        elif role == "prop":
            if img:
                other_images.append(img)
        elif role == "vehicle":
            if img:
                other_images.append(img)

    # Build the effective prompt with scene context and character/prop names
    # For establishing shots: professional baseline + full character descriptions
    # + scene context first, user's action prompt LAST (strongest position).
    # For subsequent shots: continuity prefix + context first, user's composition
    # instruction last (strongest position for the model).
    is_establishing = not establishing_frame

    # Detect action verbs in the user's prompt and amplify them.
    # The VL encoder sees static character portraits, which biases the model
    # toward static poses. Adding dynamic action descriptors helps override this.
    action_verbs = [
        "fight", "fights", "fighting", "battling", "attacks", "attacking",
        "running", "chasing", "fleeing", "charging", "lunging", "striking",
        "dodging", "blocking", "parrying", "clashing", "wielding",
        "punching", "kicking", "grabbing", "pushing", "pulling",
        "jumping", "leaping", "falling", "diving", "rolling",
        "shooting", "aiming", "throwing", "catching",
        "riding", "galloping", "sprinting", "escaping",
    ]
    user_prompt_lower = req.prompt.lower()
    has_action = any(verb in user_prompt_lower for verb in action_verbs)
    action_prefix = ""
    if has_action:
        action_prefix = "dynamic action, characters in motion"

    if is_establishing:
        # Establishing shot: now uses <sks> camera angle prompt when angles are
        # provided (front/eye/wide by default from frontend), plus scene context.
        # The Multi-Angles LoRA (strength 0.6) guides framing while the VL encoder
        # sees all 3 reference images (location + characters).
        if req.horizontal_angle is not None:
            sks_tag = angles_to_sks_prompt(
                req.horizontal_angle, req.vertical_angle or 0, req.zoom if req.zoom is not None else 1.0
            )
        else:
            sks_tag = "wide establishing shot"
        effective_prompt = build_prompt(
            model_id=req.model_id,
            scene_context=scene_context,
            shot_assets=shot_assets,
            asset_map=asset_map,
            action_prefix=action_prefix,
            user_prompt=req.prompt,
            sks_tag=sks_tag,
            is_pov=False,
            is_establishing=True,
            prompt_override=req.prompt_override,
        )
    else:
        # Subsequent shot: use camera angle controls if provided, otherwise
        # send the user's prompt directly. The multi-angles LoRA expects
        # prompts in the format "<sks> {h_direction} {v_direction} {distance}".
        preset = req.composition_preset or ""
        is_pov = preset == "pov"
        is_ots = preset in ("ots_left", "ots_right", "dirty_ots_left", "dirty_ots_right")

        if req.horizontal_angle is not None and not is_pov:
            # For OTS: reverse the horizontal angle 180° so the <sks> tag
            # describes the subject facing the camera, not the character
            # whose shoulder we're behind.
            sks_h = req.horizontal_angle
            if is_ots:
                sks_h = (sks_h + 180) % 360
            sks_tag = angles_to_sks_prompt(
                sks_h, req.vertical_angle or 0, req.zoom if req.zoom is not None else 5.0
            )
            effective_prompt = build_prompt(
                model_id=req.model_id,
                scene_context=scene_context,
                shot_assets=shot_assets,
                asset_map=asset_map,
                action_prefix=action_prefix,
                user_prompt=req.prompt,
                sks_tag=sks_tag,
                is_pov=False,
                is_establishing=False,
                prompt_override=req.prompt_override,
            )
            print(f"[routes_shots] camera angles: h={req.horizontal_angle}, v={req.vertical_angle}, zoom={req.zoom}, preset={preset}")
        elif is_pov:
            # POV: the Multi-Angles LoRA cannot handle first-person perspective.
            # Skip the <sks> tag entirely and use only descriptive text.
            effective_prompt = build_prompt(
                model_id=req.model_id,
                scene_context=scene_context,
                shot_assets=shot_assets,
                asset_map=asset_map,
                action_prefix=action_prefix,
                user_prompt=req.prompt,
                sks_tag=None,
                is_pov=True,
                is_establishing=False,
                prompt_override=req.prompt_override,
            )
            print(f"[routes_shots] POV shot: skipping <sks> tag, using descriptive text only")
        else:
            effective_prompt = build_prompt(
                model_id=req.model_id, scene_context=scene_context, shot_assets=shot_assets,
                asset_map=asset_map, action_prefix=action_prefix, user_prompt=req.prompt,
                is_pov=True, prompt_override=req.prompt_override,
            )

    # Find previous shot in the same scene for action continuity
    prev_frame_image = None
    establishing_seed = None
    shot_index_in_scene = 0
    if shot and shot.get("scene_id"):
        all_shots = _load_shots(shot_project_id)
        scene_shots = [s for s in all_shots if s.get("scene_id") == shot.get("scene_id") and s["id"] != req.shot_id]
        scene_shots.sort(key=lambda s: s.get("sequence_order", 0))
        current_order = shot.get("sequence_order", 0)
        prev_shots = [s for s in scene_shots if s.get("sequence_order", 0) < current_order and s.get("frame_image_path")]
        shot_index_in_scene = len(prev_shots)
        if prev_shots:
            prev_shots.sort(key=lambda s: s.get("sequence_order", 0), reverse=True)
            prev_frame_image = prev_shots[0]["frame_image_path"]
            print(f"[routes_shots] continuity: using prev shot frame {prev_frame_image}")
            # Extract seed from the establishing shot's recipe for seed continuity
            est_recipe = prev_shots[-1].get("generation_recipe") or {}
            est_seed = est_recipe.get("seed") if isinstance(est_recipe, dict) else None
            print(f"[routes_shots] continuity: establishing shot recipe seed={est_seed}, recipe type={type(est_recipe).__name__}")
            if est_seed is not None:
                establishing_seed = est_seed
                print(f"[routes_shots] continuity: using establishing seed {est_seed}")

    # Build ref_paths.
    # ESTABLISHING SHOT: 3 refs (location + characters/props) — uses the
    #   qwen_image_edit_establishing workflow with 3 LoadImage nodes.
    # SUBSEQUENT SHOTS: 2 refs (establishing frame + previous shot frame) — uses
    #   the qwen_image_edit workflow with LoadImage nodes. The establishing frame
    #   provides scene/character identity; the previous shot frame provides
    #   action continuity (e.g. character pose from the prior angle).
    ref_paths = []
    if establishing_frame:
        ref_paths.append(establishing_frame)
        if prev_frame_image and prev_frame_image != establishing_frame and not targeted_edit:
            ref_paths.append(prev_frame_image)
            print(f"[routes_shots] ref_paths (subsequent): establishing + prev shot frame")
        else:
            print(f"[routes_shots] ref_paths (subsequent): establishing frame only")
    else:
        if location_image:
            ref_paths.append(location_image)
        if character_images:
            ref_paths.append(character_images[0])
        if len(character_images) > 1 and len(ref_paths) < 3:
            ref_paths.append(character_images[1])
        elif other_images and len(ref_paths) < 3:
            ref_paths.append(other_images[0])
        print(f"[routes_shots] ref_paths (establishing): {ref_paths}")
    # Add any explicitly passed refs not already included
    for r in (req.reference_image_paths or []):
        if r not in ref_paths:
            ref_paths.append(r)

    ref_paths = _shot_reference_paths(
        shot_assets, asset_map, ref_paths, establishing_frame, req.reference_image_paths, req.model_id,
        reference_limit=driver.get_info().max_reference_images,
        project_id=shot_project_id,
    )
    if req.model_id == "qwen_image_edit" and not (req.prompt_override and req.prompt_override.strip()):
        effective_prompt = build_qwen_reference_prompt(effective_prompt, shot_assets, asset_map, ref_paths, establishing_frame)
    if edit_instruction:
        effective_prompt = f"{effective_prompt} {edit_instruction}."
    if len(effective_prompt) > 4000:
        raise HTTPException(status_code=400, detail="The combined shot prompt and recipe instructions exceed 4000 characters. Shorten the prompt or asset descriptions.")

    print(f"[routes_shots] characters={len(character_images)}, location={'yes' if location_image else 'no'}, has_establishing={'yes' if establishing_frame else 'no'}, action={'yes' if has_action else 'no'}")
    print(f"[routes_shots] effective_prompt={effective_prompt}")
    print(f"[routes_shots] ref_paths={ref_paths}")

    # Default negative prompt — kept short for qwen_image_edit (cfg=1 means
    # minimal negative guidance influence)
    base_negative = "deformed, extra limbs, blurry, low quality, watermark, text"
    if has_action:
        base_negative = "static pose, standing still, " + base_negative
    if is_establishing:
        base_negative = "close-up shot, cropped environment, " + base_negative
    effective_negative = req.negative_prompt or base_negative
    print(f"[routes_shots] effective_negative={effective_negative}")

    # Denoise: user override > defaults.
    # For qwen_image_edit: always 1.0. The VL encoder provides scene/character
    # consistency via reference images. Lower denoise locks the latent and
    # produces near-identical copies of the establishing frame.
    denoise = None
    if req.model_id == "qwen_image_edit":
        if req.denoise is not None:
            denoise = req.denoise
        elif establishing_frame:
            # All subsequent shots: denoise=1.0. The VL encoder sees the
            # establishing frame (image1) for scene/character consistency.
            # At denoise=0.8 with 4 steps, the latent dominates and the output
            # looks identical to the establishing frame. denoise=1.0 gives the
            # model freedom to change camera angle and composition while still
            # maintaining consistency through VL context.
            denoise = 1.0
        else:
            denoise = 1.0
        print(f"[routes_shots] using denoise={denoise} (action={has_action}, establishing={not bool(establishing_frame)})")

    from core.drivers.base import ImageGenerationRequest
    # Seed: for subsequent shots, use a DIFFERENT seed than the establishing shot.
    # With denoise=1.0, the model generates from noise. Same seed + same VL refs
    # = identical output. A different seed ensures the model explores a different
    # composition/camera angle.
    effective_seed = req.seed
    if effective_seed is None:
        if establishing_seed is not None:
            # Each subsequent shot gets a unique seed offset by its position
            # in the scene, so shots 2, 3, 4... all get different seeds.
            effective_seed = (establishing_seed + 1 + shot_index_in_scene) % (2**32)
            print(f"[routes_shots] using offset seed for variation: {effective_seed} (establishing was {establishing_seed}, shot index {shot_index_in_scene})")
        else:
            effective_seed = random.randint(0, 2**32 - 1)
            print(f"[routes_shots] using random seed: {effective_seed}")

    extra_params = {}
    if req.cfg is not None:
        extra_params["cfg"] = req.cfg
    if req.steps is not None:
        extra_params["steps"] = req.steps
    extra_params["shot_type"] = "establishing" if is_establishing else "subsequent"
    if req.composition_preset:
        extra_params["composition_preset"] = req.composition_preset
    # Merge caller-supplied extra_params (e.g. loras)
    if req.extra_params:
        extra_params.update(req.extra_params)
    if targeted_edit:
        extra_params.update({
            "edit_scope": req.edit_scope,
            "target_asset_id": req.target_asset_id,
            "target_asset_name": req.target_asset_name,
            "edit_region": req.edit_region,
            "source_frame_path": establishing_frame,
            "source_frame_version": targeted_source_version,
        })

    gen_req = ImageGenerationRequest(
        prompt=effective_prompt,
        negative_prompt=effective_negative,
        width=req.width,
        height=req.height,
        seed=effective_seed,
        reference_image_paths=ref_paths,
        denoise_strength=denoise,
        extra_params=extra_params,
    )

    submitted_at = now_iso()
    info = driver.get_info()
    estimate = estimate_resource(
        model_id=req.model_id,
        modality="image",
        width=req.width,
        height=req.height,
        reference_count=len(ref_paths),
        steps=extra_params.get("steps"),
        **driver_estimate_options(info, req.model_id),
    )
    response = await driver.generate(gen_req)
    response.metadata = attach_estimate_metadata(
        response.metadata,
        estimate,
        submitted_at=submitted_at,
        status=response.status.value,
        output_count=len(getattr(response, "image_urls", None) or getattr(response, "image_paths", None) or []),
    )
    image_job_id = getattr(response, "job_id", None)
    if image_job_id:
        upsert_job(
            "image",
            image_job_id,
            project_id=shot_project_id,
            status=response.status.value,
            request_snapshot={
                "shot_id": req.shot_id,
                "model_id": req.model_id,
                "request": gen_req.model_dump(),
                "resource_estimate": response.metadata["resource_estimate"],
            },
            result_snapshot=response.model_dump(),
            error=getattr(response, "error_message", None),
        )
    if response.status == GenerationStatus.FAILED:
        return response.model_dump()

    # Store recipe in shot
    if shot:
        sampler = next(iter(response.metadata.get("samplers", [])), {})
        recipe = GenerationRecipe(
            resolved_prompt=effective_prompt,
            resolved_negative_prompt=effective_negative,
            seed=effective_seed,
            model_id=req.model_id,
            workflow_hash=response.metadata.get("workflow_hash"),
            params={
                "user_prompt": req.prompt,
                "linked_reference_paths": req.reference_image_paths,
                "execution": response.metadata,
                "resource_estimate": response.metadata.get("resource_estimate"),
                "resource_actual": response.metadata.get("resource_actual"),
                "checkpoint_override": extra_params.get("checkpoint_override"),
                "megapixels": extra_params.get("megapixels"),
                "width": req.width, "height": req.height,
                "cfg": sampler.get("cfg", extra_params.get("cfg", req.cfg)),
                "steps": sampler.get("steps", extra_params.get("steps", req.steps)),
                "horizontal_angle": req.horizontal_angle,
                "vertical_angle": req.vertical_angle,
                "zoom": req.zoom,
                "prompt_override": req.prompt_override,
                "composition_preset": req.composition_preset,
                "loras": extra_params.get("loras", []),
                "frame_revision": (targeted_source_version + 1) if targeted_edit and targeted_source_version is not None else shot.get("frame_revision", 1),
                "edit": {
                    "scope": req.edit_scope,
                    "target_asset_id": req.target_asset_id,
                    "target_asset_name": req.target_asset_name,
                    "region": req.edit_region,
                    "source_frame_path": establishing_frame,
                    "source_frame_version": targeted_source_version,
                } if targeted_edit else None,
            },
            reference_paths=ref_paths,
            denoise=denoise,
        )
        async with _vault_write_lock():
            shots = _load_shots(shot_project_id)
            for latest in shots:
                if latest["id"] == req.shot_id:
                    latest["generation_recipe"] = recipe.model_dump()
                    if targeted_edit and targeted_source_version is not None:
                        latest["frame_revision"] = targeted_source_version + 1
                    latest["status"] = ShotStatus.PLANNED.value
                    _save_shots(shot_project_id, shots)
                    break

    return response.model_dump()


@router.post("/targeted-edit")
async def generate_targeted_edit(req: TargetedEditRequest):
    """Run a scoped edit against the current frame and preserve its provenance."""
    shot = _find_shot(req.project_id, req.shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    source_frame = req.source_frame_path or shot.get("frame_image_path")
    if not source_frame:
        raise HTTPException(status_code=400, detail="Targeted edit requires a current frame")
    recipe_params = (shot.get("generation_recipe") or {}).get("params") or {}
    frame_request = ShotFrameGenerateRequest(
        shot_id=req.shot_id,
        prompt=req.prompt,
        negative_prompt=req.negative_prompt,
        model_id=req.model_id,
        width=req.width or recipe_params.get("width") or 1024,
        height=req.height or recipe_params.get("height") or 1024,
        seed=req.seed,
        denoise=req.denoise,
        cfg=req.cfg,
        steps=req.steps,
        reference_image_paths=req.reference_image_paths,
        extra_params=req.extra_params,
        edit_scope=req.edit_scope,
        target_asset_id=req.target_asset_id,
        target_asset_name=req.target_asset_name,
        edit_region=req.edit_region,
        source_frame_path=source_frame,
        source_frame_version=req.source_frame_version,
    )
    return await generate_shot_frame(frame_request)


@router.get("/status/{job_id}")
async def check_generation_status(job_id: str, model_id: str = "qwen_image_edit"):
    """Check the status of a generation job."""
    driver = get_image_driver(model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown model: {model_id}")
    response = await driver.check_status(job_id)
    record = read_job("image", job_id)
    request_snapshot = record.get("request_snapshot", {}) if record else {}
    estimate_data = request_snapshot.get("resource_estimate") if isinstance(request_snapshot, dict) else None
    if isinstance(estimate_data, dict):
        try:
            estimate = ResourceEstimate.model_validate(estimate_data)
            response.metadata = attach_estimate_metadata(
                response.metadata,
                estimate,
                submitted_at=estimate_data.get("submitted_at") or now_iso(),
                status=response.status.value,
                output_count=len(getattr(response, "image_urls", None) or getattr(response, "image_paths", None) or []),
            )
        except Exception:
            pass
    upsert_job(
        "image",
        job_id,
        project_id=record.get("project_id") if record else None,
        status=response.status.value,
        result_snapshot=response.model_dump(),
        error=getattr(response, "error_message", None),
    )
    return response.model_dump()


@router.get("/{project_id}/{shot_id}")
async def get_shot(project_id: str, shot_id: str):
    s = _find_shot(project_id, shot_id)
    if not s:
        raise HTTPException(status_code=404, detail="Shot not found")
    return s


@router.put("/{project_id}/reorder")
async def reorder_shots(project_id: str, shot_ids: List[str]):
    """Bulk reorder shots by providing an ordered list of shot IDs."""
    shots = _load_shots(project_id)
    shot_map = {s["id"]: s for s in shots}
    reordered = []
    for idx, sid in enumerate(shot_ids):
        if sid in shot_map:
            shot_map[sid]["sequence_order"] = idx
            shot_map[sid]["updated_at"] = datetime.utcnow().isoformat()
            reordered.append(shot_map[sid])
    # Append any shots not in the reorder list (e.g. new ones)
    for s in shots:
        if s["id"] not in shot_ids:
            reordered.append(s)
    _save_shots(project_id, reordered)
    return {"status": "ok", "count": len(reordered)}


@router.put("/{project_id}/{shot_id}")
async def update_shot(project_id: str, shot_id: str, updates: dict):
    shots = _load_shots(project_id)
    for s in shots:
        if s["id"] == shot_id:
            previous_scene_id = s.get("scene_id")
            previous_assets = s.get("assets", [])
            next_scene_id = updates.get("scene_id", previous_scene_id)
            assets_updated = "assets" in updates
            previous_scene_asset_ids = set(s.get("scene_asset_ids") or [])
            previous_shot_asset_ids = set(s.get("shot_asset_ids") or [])
            previous_excluded_ids = set(s.get("excluded_scene_asset_ids") or [])
            previous_plan_ids = {
                item["asset_id"] for item in (s.get("screenplay_assets") or []) if item.get("asset_id")
            }
            excluded_plan_ids = set(s.get("excluded_screenplay_asset_ids") or [])

            if assets_updated:
                next_assets = updates.get("assets") or []
                # Version pins are edited through their own endpoint. A stale
                # full asset list (e.g. a retention edit) cannot replace them.
                previous_pins = {
                    item["asset_id"]: item["primary_image_pin"] for item in previous_assets
                    if isinstance(item, dict) and item.get("asset_id") and item.get("primary_image_pin")
                }
                cleaned_assets = []
                for item in next_assets:
                    if not isinstance(item, dict):
                        continue
                    ref = {key: value for key, value in item.items() if key != "primary_image_pin"}
                    if ref.get("asset_id") in previous_pins:
                        ref["primary_image_pin"] = previous_pins[ref["asset_id"]]
                    cleaned_assets.append(ref)
                next_assets = cleaned_assets
                updates = {**updates, "assets": next_assets}
                if next_scene_id != previous_scene_id:
                    next_scene_asset_ids = set()
                    next_shot_asset_ids = {
                        item.get("asset_id") for item in next_assets
                        if isinstance(item, dict) and item.get("asset_id")
                    }
                    next_excluded_ids = set()
                else:
                    scene = next(
                        (item for item in _load_scenes(project_id) if item.get("id") == next_scene_id),
                        None,
                    )
                    recipe_ids = {
                        item["asset_id"]
                        for item in build_scene_recipe_assets(scene, _load_assets(project_id))
                        if item.get("asset_id")
                    } if scene else set()
                    previous_ids = {
                        item.get("asset_id") for item in previous_assets
                        if isinstance(item, dict) and item.get("asset_id")
                    }
                    if "scene_asset_ids" not in s:
                        previous_scene_asset_ids = previous_ids.intersection(recipe_ids)
                    if "shot_asset_ids" not in s:
                        previous_shot_asset_ids = previous_ids - previous_scene_asset_ids - previous_plan_ids
                    next_by_id = {
                        item.get("asset_id"): item for item in next_assets
                        if isinstance(item, dict) and item.get("asset_id")
                    }
                    previous_by_id = {
                        item.get("asset_id"): item for item in previous_assets
                        if isinstance(item, dict) and item.get("asset_id")
                    }
                    next_ids = set(next_by_id)
                    next_shot_asset_ids = previous_shot_asset_ids.intersection(next_ids)
                    auto_ids = previous_scene_asset_ids | previous_plan_ids
                    for asset_id, item in next_by_id.items():
                        if asset_id not in auto_ids or previous_by_id.get(asset_id) != item:
                            next_shot_asset_ids.add(asset_id)
                    excluded_plan_ids.update(previous_plan_ids.intersection(previous_ids - next_ids))
                    excluded_plan_ids.difference_update(next_ids)
                    next_excluded_ids = (previous_excluded_ids | (previous_scene_asset_ids - next_ids))
                    next_excluded_ids.intersection_update(recipe_ids)
                    next_excluded_ids.difference_update(next_ids)
                    next_scene_asset_ids = previous_scene_asset_ids.intersection(recipe_ids, next_ids)

            s.update(updates)
            if next_scene_id != previous_scene_id:
                s.pop("screenplay_assets", None)
                s.pop("excluded_screenplay_asset_ids", None)
                s["script_breakdown_index"] = updates.get("script_breakdown_index")
            elif assets_updated and "screenplay_assets" in s:
                s["excluded_screenplay_asset_ids"] = sorted(excluded_plan_ids)
            if assets_updated:
                s["scene_asset_ids"] = list(dict.fromkeys(next_scene_asset_ids))
                s["shot_asset_ids"] = list(dict.fromkeys(next_shot_asset_ids))
                s["excluded_scene_asset_ids"] = list(dict.fromkeys(next_excluded_ids))
                if next_scene_id != previous_scene_id:
                    new_scene = next(
                        (item for item in _load_scenes(project_id) if item.get("id") == next_scene_id),
                        None,
                    )
                    if new_scene:
                        sync_scene_recipe_into_shot(
                            s, build_scene_recipe_assets(new_scene, _load_assets(project_id))
                        )
            elif next_scene_id != previous_scene_id:
                s["scene_asset_ids"] = []
                s["shot_asset_ids"] = list(dict.fromkeys(
                    item.get("asset_id") for item in previous_assets
                    if isinstance(item, dict) and item.get("asset_id")
                ))
                s["excluded_scene_asset_ids"] = []
                new_scene = next(
                    (item for item in _load_scenes(project_id) if item.get("id") == next_scene_id),
                    None,
                )
                if new_scene:
                    sync_scene_recipe_into_shot(
                        s, build_scene_recipe_assets(new_scene, _load_assets(project_id))
                    )

            s["updated_at"] = datetime.utcnow().isoformat()
            _save_shots(project_id, shots)

            # Auto-save establishing frame for the scene
            # - If no establishing frame exists yet, set it
            # - If this shot IS an establishing shot, update it (regenerated)
            frame_path = updates.get("frame_image_path")
            scene_id = s.get("scene_id")
            shot_type = s.get("shot_type", "")
            if frame_path and scene_id:
                scenes = _load_scenes(project_id)
                for sc in scenes:
                    if sc["id"] == scene_id:
                        should_update = False
                        if not sc.get("establishing_frame_path"):
                            should_update = True
                        if should_update:
                            sc["establishing_frame_path"] = frame_path
                            sc["updated_at"] = datetime.utcnow().isoformat()
                            _save_scenes(project_id, scenes)
                            print(f"[routes_shots] auto-saved establishing frame for scene {scene_id}: {frame_path}")
                        break

            return s
    raise HTTPException(status_code=404, detail="Shot not found")


@router.put("/{project_id}/{shot_id}/assets/{asset_id}/primary-version")
async def set_shot_asset_primary_version(
    project_id: str, shot_id: str, asset_id: str, req: ShotPrimaryImagePinRequest,
):
    if project_id in {"", ".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = VAULT_DIR.resolve() / project_id
    if project_dir.resolve() != project_dir or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((item for item in shots if item["id"] == shot_id), None)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        binding = next((item for item in shot.get("assets", []) if item.get("asset_id") == asset_id), None)
        if not binding:
            raise HTTPException(status_code=404, detail="Asset is not bound to this shot")
        pin = None
        if req.version is not None:
            asset = next((item for item in _load_assets(project_id) if item["id"] == asset_id), None)
            version = next(
                (item for item in primary_image_versions(asset) if item["version"] == req.version),
                None,
            ) if asset else None
            if not version or project_primary_image_path(VAULT_DIR, project_id, version["image_url"]) is None:
                raise HTTPException(status_code=404, detail="Primary image version is missing from this project")
            pin = {"version": req.version, "image_url": version["image_url"]}

        if binding.get("primary_image_pin") != pin:
            if pin:
                binding["primary_image_pin"] = pin
            else:
                binding.pop("primary_image_pin", None)
            shot["updated_at"] = datetime.utcnow().isoformat()
            _save_shots(project_id, shots)
        return shot


@router.delete("/video/take")
async def delete_video_take(project_id: str, shot_id: str, take_id: str):
    """Delete a video take from a shot.

    Removes the take from video_takes[], deletes the MP4 file from the vault.
    If the deleted take was the active (selected) one:
    - Promotes the most recent remaining take to active (re-extracts last frame)
    - If no takes remain, clears video_clip_path, last_frame_path, and resets status
    """
    shots = _load_shots(project_id)
    shot = next((s for s in shots if s["id"] == shot_id), None)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")

    takes = shot.get("video_takes", [])
    take_to_delete = next((t for t in takes if t["id"] == take_id), None)
    if not take_to_delete:
        raise HTTPException(status_code=404, detail="Take not found")

    was_selected = take_to_delete.get("selected", False)
    take_path = take_to_delete.get("path", "")

    async with _vault_write_lock():
        # Delete the MP4 file from vault
        if take_path and take_path.startswith("/assets/"):
            local_file = VAULT_DIR / take_path[len("/assets/"):]
            if local_file.exists():
                try:
                    local_file.unlink()
                    print(f"[routes_shots] deleted take file: {local_file}")
                except Exception as e:
                    print(f"[routes_shots] failed to delete take file: {e}")

        # Also delete spliced retake file if it exists
        spliced_path = shot.get("video_clip_path", "")
        if take_to_delete.get("retake_of") and spliced_path.startswith("/assets/"):
            spliced_file = VAULT_DIR / spliced_path[len("/assets/"):]
            if spliced_file.exists() and spliced_file != local_file:
                try:
                    spliced_file.unlink()
                    print(f"[routes_shots] deleted spliced file: {spliced_file}")
                except Exception as e:
                    print(f"[routes_shots] failed to delete spliced file: {e}")

        # Remove the take from the list
        takes = [t for t in takes if t["id"] != take_id]
        shot["video_takes"] = takes

        if was_selected:
            if takes:
                # Promote the last remaining take to active
                takes[-1]["selected"] = True
                shot["video_clip_path"] = takes[-1]["path"]
                shot["video_takes"] = takes

                # Re-extract last frame from the new active take
                shot_folder = _shot_dir(project_id, shot_id)
                last_frame_path = shot_folder / "last_frame.png"
                if await asyncio.to_thread(_extract_last_frame, takes[-1]["path"], last_frame_path):
                    shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot_id}/last_frame.png"
                else:
                    shot["last_frame_path"] = None
            else:
                # No takes left — clear video state
                shot["video_clip_path"] = None
                shot["last_frame_path"] = None
                shot["status"] = ShotStatus.PLANNED.value

        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

    return {"status": "deleted", "take_id": take_id, "remaining_takes": len(takes)}


@router.delete("/{project_id}/{shot_id}")
async def delete_shot(project_id: str, shot_id: str):
    shots = _load_shots(project_id)
    filtered = [s for s in shots if s["id"] != shot_id]
    if len(filtered) == len(shots):
        raise HTTPException(status_code=404, detail="Shot not found")
    _save_shots(project_id, filtered)
    return {"status": "deleted", "id": shot_id}


# =============================================================================
# Shot Variation Generation - Build scene in frames from a base shot
# =============================================================================

@router.post("/variation")
async def generate_shot_variation(req: ShotVariationRequest):
    """Create a new shot as a variation of an existing shot's frame.

    Copies the source shot's frame as a reference image and generates a new
    frame with the variation prompt (different angle, composition, or action).
    The new shot inherits the scene_id and assets from the source shot.
    """
    source_shot = _find_shot(req.project_id, req.source_shot_id)
    if not source_shot:
        raise HTTPException(status_code=404, detail="Source shot not found")

    if not source_shot.get("frame_image_path"):
        raise HTTPException(status_code=400, detail="Source shot has no frame to vary from")

    # Create the new shot
    new_shot_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()

    # Inherit assets from source shot
    inherited_assets = source_shot.get("assets", [])

    new_shot = {
        "id": new_shot_id,
        "project_id": req.project_id,
        "scene_id": req.scene_id or source_shot.get("scene_id"),
        "name": req.name,
        "shot_type": req.shot_type.value,
        "status": ShotStatus.DRAFT.value,
        "description": req.prompt,
        "notes": f"Variation of: {source_shot.get('name', '')}",
        "sequence_order": len(_load_shots(req.project_id)),
        "assets": inherited_assets,
        "frame_image_path": None,
        "angle_images": {},
        "video_clip_path": None,
        "video_takes": [],
        "audio_clip_path": None,
        "last_frame_path": None,
        "camera_params": None,
        "camera_movement": None,
        "generation_recipe": None,
        "created_at": now,
        "updated_at": now,
    }

    binding_fields = ("scene_asset_ids", "shot_asset_ids", "excluded_scene_asset_ids")
    for field in binding_fields:
        if field in source_shot:
            new_shot[field] = list(source_shot[field] or [])

    moved_to_another_scene = new_shot["scene_id"] != source_shot.get("scene_id")
    if moved_to_another_scene:
        new_shot["scene_asset_ids"] = []
        new_shot["shot_asset_ids"] = list(dict.fromkeys(
            item.get("asset_id") for item in inherited_assets
            if isinstance(item, dict) and item.get("asset_id")
        ))
        new_shot["excluded_scene_asset_ids"] = []

    new_scene = next(
        (item for item in _load_scenes(req.project_id) if item.get("id") == new_shot["scene_id"]),
        None,
    )
    if new_scene:
        # This also infers provenance for legacy source shots without metadata.
        sync_scene_recipe_into_shot(
            new_shot, build_scene_recipe_assets(new_scene, _load_assets(req.project_id))
        )
    source_recipe = source_shot.get("generation_recipe") or {}
    source_params = source_recipe.get("params") or {}
    same_model = source_recipe.get("model_id") == req.model_id
    linked_paths = req.reference_image_paths
    if linked_paths is None:
        linked_paths = source_params.get("linked_reference_paths") or []
    driver = get_image_driver(req.model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown model: {req.model_id}")

    # Build reference paths: source frame first, then bound asset images
    asset_map = {a["id"]: a for a in _load_assets(req.project_id)}
    ref_paths = _shot_reference_paths(
        inherited_assets, asset_map, [], source_shot["frame_image_path"], linked_paths, req.model_id,
        reference_limit=driver.get_info().max_reference_images,
        project_id=req.project_id,
    )
    effective_prompt = req.prompt
    if req.model_id == "qwen_image_edit":
        effective_prompt = build_qwen_reference_prompt(req.prompt, inherited_assets, asset_map, ref_paths, source_shot["frame_image_path"])
    if len(effective_prompt) > 4000:
        raise HTTPException(status_code=400, detail="The variation prompt and recipe instructions exceed 4000 characters.")
    effective_seed = req.seed if req.seed is not None else random.randint(0, 2**32 - 1)
    effective_negative = req.negative_prompt if req.negative_prompt is not None else source_recipe.get("resolved_negative_prompt")
    extra_params = {key: source_params[key] for key in ("cfg", "steps", "loras", "checkpoint_override", "megapixels")
                    if same_model and source_params.get(key) is not None}
    extra_params.update(req.extra_params)
    denoise = req.denoise if req.denoise is not None else (source_recipe.get("denoise") if same_model else None)

    # Generate the frame using the edit driver (supports reference images)
    from core.drivers.base import ImageGenerationRequest
    try:
        gen_req = ImageGenerationRequest(
            prompt=effective_prompt,
            negative_prompt=effective_negative,
            width=req.width if req.width is not None else source_params.get("width") or 1024,
            height=req.height if req.height is not None else source_params.get("height") or 1024,
            seed=effective_seed,
            reference_image_paths=ref_paths,
            denoise_strength=denoise,
            extra_params=extra_params,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid variation settings: {exc.errors()[0]['msg']}") from exc
    response = await driver.generate(gen_req)
    if response.status == GenerationStatus.FAILED:
        return {"shot": new_shot, "generation": response.model_dump()}

    # Store recipe
    sampler = next(iter(response.metadata.get("samplers", [])), {})
    recipe = GenerationRecipe(
        resolved_prompt=effective_prompt,
        resolved_negative_prompt=effective_negative,
        seed=effective_seed,
        model_id=req.model_id,
        workflow_hash=response.metadata.get("workflow_hash"),
        params={**extra_params, "width": gen_req.width, "height": gen_req.height, "user_prompt": req.prompt,
                "linked_reference_paths": linked_paths, "execution": response.metadata,
                "cfg": sampler.get("cfg", extra_params.get("cfg")), "steps": sampler.get("steps", extra_params.get("steps"))},
        reference_paths=ref_paths,
        denoise=denoise,
    )
    new_shot["generation_recipe"] = recipe.model_dump()
    new_shot["status"] = ShotStatus.PLANNED.value

    # Update shot in storage
    shots = _load_shots(req.project_id)
    new_shot["sequence_order"] = len(shots)
    shots.append(new_shot)
    _save_shots(req.project_id, shots)

    return {
        "shot": new_shot,
        "generation": response.model_dump(),
    }


# =============================================================================
# Camera Direction - Multi-Angle Generation
# =============================================================================

@router.post("/angles")
async def generate_camera_angles(req: MultiAngleRequest):
    """Generate multiple camera angles from a reference frame.

    Supports two methods:
    - qwen_multiangle: Uses Qwen Image Edit + Multiple-Angles-LoRA with <sks> prompt format
    - 3d_camera: Uses depth-based 3D camera reconstruction
    """
    if req.method == "qwen_multiangle":
        # Use ComfyImageDriver with qwen_multiangle workflow
        # Each angle gets its own <sks> prompt appended to base_prompt
        driver = get_image_driver("qwen_multiangle")
        if not driver:
            raise HTTPException(status_code=400, detail="Qwen Multiangle driver not available")

        # Build reference image list: source frame first, then additional refs
        ref_paths = [req.source_image_path] + req.reference_image_paths

        # Generate all angles as sub-jobs
        import uuid as _uuid
        parent_job_id = str(_uuid.uuid4())
        sub_jobs = []

        for angle in req.angles:
            angle_prompt = QWEN_MULTIANGLE_PROMPTS.get(angle, "")
            full_prompt = f"{req.base_prompt or ''} {angle_prompt}".strip()

            from core.drivers.base import ImageGenerationRequest
            gen_req = ImageGenerationRequest(
                prompt=full_prompt,
                width=req.width,
                height=req.height,
                seed=req.seed,
                reference_image_paths=ref_paths,
            )
            response = await driver.generate(gen_req)
            sub_jobs.append({
                "sub_job_id": response.job_id,
                "angle": angle.value,
                "status": response.status,
                "error_message": response.error_message,
            })

        all_failed = all(sub["status"] == GenerationStatus.FAILED for sub in sub_jobs)
        return {
            "job_id": parent_job_id,
            "status": "failed" if all_failed else "processing",
            "error_message": (next((sub["error_message"] for sub in sub_jobs if sub["error_message"]), None)
                              or "No camera-angle jobs were submitted") if all_failed else None,
            "method": "qwen_multiangle",
            "sub_jobs": sub_jobs,
            "angles": [a.value for a in req.angles],
        }

    elif req.method == "3d_camera":
        from core.drivers.comfy_camera import ComfyCameraDriver
        driver = ComfyCameraDriver()
        response = await driver.generate_angles(req)
        return response.model_dump()

    else:
        raise HTTPException(status_code=400, detail=f"Unknown method: {req.method}")


@router.get("/angles/status/{job_id}")
async def check_angles_status(job_id: str, model_id: str = "qwen_multiangle"):
    """Check the status of a multi-angle generation job."""
    if model_id == "qwen_multiangle":
        driver = get_image_driver("qwen_multiangle")
        if not driver:
            raise HTTPException(status_code=400, detail="Qwen Multiangle driver not available")
        response = await driver.check_status(job_id)
        return response.model_dump()
    else:
        from core.drivers.comfy_camera import ComfyCameraDriver
        driver = ComfyCameraDriver()
        response = await driver.check_status(job_id)
        return response.model_dump()


# =============================================================================
# Shot Video Generation (multi-take, model-aware references)
# =============================================================================

# Active job metadata must survive a backend restart so a completed provider job
# can still be attached to its shot. Keep it outside VAULT_DIR, which is mounted
# as public static assets.
VIDEO_JOB_STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "video_jobs"
_video_jobs: dict = {}


def _persist_video_job_ledger(
    job_id: str,
    info: dict,
    status: str,
    *,
    error: str | None = None,
    result: dict | None = None,
) -> None:
    upsert_job(
        "video",
        job_id,
        project_id=info.get("project_id"),
        status=status,
        request_snapshot=info.get("request"),
        state=info,
        result_snapshot=result,
        error=error,
    )


def _video_job_file(project_id: str) -> Path:
    project_key = hashlib.sha256(project_id.encode("utf-8")).hexdigest()
    return VIDEO_JOB_STATE_DIR / f"{project_key}.json"


def _read_video_jobs(project_id: str) -> dict:
    path = _video_job_file(project_id)
    try:
        with path.open("r", encoding="utf-8") as file:
            value = json.load(file)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_video_jobs(project_id: str, jobs: dict) -> None:
    path = _video_job_file(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(redact_sensitive(jobs), file, indent=2, default=str)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _find_persisted_video_job(job_id: str) -> Optional[dict]:
    if not VIDEO_JOB_STATE_DIR.exists():
        return None
    for path in VIDEO_JOB_STATE_DIR.glob("*.json"):
        try:
            with path.open("r", encoding="utf-8") as file:
                jobs = json.load(file)
            info = jobs.get(job_id) if isinstance(jobs, dict) else None
            if isinstance(info, dict) and info.get("project_id"):
                return info
        except (OSError, json.JSONDecodeError):
            continue
    return None


async def _register_video_job(job_id: str, info: dict) -> None:
    _video_jobs[job_id] = info
    project_id = info.get("project_id")
    if not project_id:
        return
    try:
        _persist_video_job_ledger(job_id, info, "processing")
        async with _vault_write_lock():
            jobs = await asyncio.to_thread(_read_video_jobs, project_id)
            jobs[job_id] = info
            await asyncio.to_thread(_write_video_jobs, project_id, jobs)
    except Exception as exc:
        # The provider has already accepted the job. Keep current-process
        # tracking alive if local disk persistence is temporarily unavailable.
        print(f"[routes_shots] could not persist video job metadata: {type(exc).__name__}")


async def _get_video_job(job_id: str) -> Optional[dict]:
    info = _video_jobs.get(job_id)
    if info:
        return info
    info = await asyncio.to_thread(_find_persisted_video_job, job_id)
    if info:
        _video_jobs[job_id] = info
    return info


async def _remove_video_job(job_id: str, project_id: Optional[str] = None) -> None:
    info = _video_jobs.get(job_id)
    project_id = project_id or (info or {}).get("project_id")
    if project_id:
        try:
            async with _vault_write_lock():
                jobs = await asyncio.to_thread(_read_video_jobs, project_id)
                if job_id in jobs:
                    del jobs[job_id]
                    if jobs:
                        await asyncio.to_thread(_write_video_jobs, project_id, jobs)
                    else:
                        await asyncio.to_thread(_video_job_file(project_id).unlink, missing_ok=True)
        except Exception as exc:
            print(f"[routes_shots] could not remove persisted video job metadata: {type(exc).__name__}")
    _video_jobs.pop(job_id, None)


async def _download_video_to_vault(project_id: str, shot_id: str, video_url: str, take_id: str) -> str:
    """Download a generated video URL to the Vault and return the local served path."""
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.get(video_url)
            if resp.status_code != 200:
                return video_url  # Fallback to remote URL
            video_bytes = resp.content
    except Exception:
        return video_url  # Fallback to remote URL

    shot_folder = _shot_dir(project_id, shot_id)
    filename = f"take_{take_id}.mp4"
    filepath = shot_folder / filename
    await asyncio.to_thread(filepath.write_bytes, video_bytes)
    return f"/assets/{project_id}/shots/{shot_id}/{filename}"


def _extract_last_frame(video_path: str, output_path: Path) -> bool:
    """Extract the last frame of a video as a PNG using ffmpeg.

    Returns True on success, False on failure.
    """
    # Resolve /assets/... URLs to local paths
    resolved = _resolve_asset_path(video_path)
    if not resolved:
        return False
    video_path = resolved

    try:
        result = subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-0.1", "-i", video_path,
             "-frames:v", "1", "-q:v", "2", str(output_path)],
            capture_output=True, text=True, timeout=15,
        )
        return result.returncode == 0 and output_path.exists()
    except Exception:
        return False


def _extract_first_frame(video_path: str, output_path: Path) -> bool:
    """Extract the first frame of a video as a PNG using ffmpeg.

    Returns True on success, False on failure.
    """
    import subprocess
    if video_path.startswith("/assets/"):
        local = VAULT_DIR / video_path[len("/assets/"):]
        if not local.exists():
            return False
        video_path = str(local)
    elif not Path(video_path).exists():
        return False

    try:
        result = subprocess.run(
            ["ffmpeg", "-y", "-i", video_path,
             "-frames:v", "1", "-q:v", "2", str(output_path)],
            capture_output=True, text=True, timeout=15,
        )
        return result.returncode == 0 and output_path.exists()
    except Exception:
        return False


def _append_bound_video_references(
    driver, shot: dict, reference_paths: list[str], mode: VideoGenerationMode,
    asset_map: Optional[dict] = None,
    project_id: Optional[str] = None,
) -> list[str]:
    """Append current shot-bound images when the selected R2V workflow accepts image references."""
    info = driver.get_info()
    if mode != VideoGenerationMode.R2V or "reference_to_video" not in info.supported_features:
        return list(reference_paths)
    merged = list(reference_paths)
    seen = set(merged)
    limit = max(0, info.max_reference_images or 0)
    asset_map = asset_map or {}
    for asset in shot.get("assets", []):
        if not isinstance(asset, dict):
            continue
        image_path = _required_asset_reference(asset, asset_map.get(asset.get("asset_id")), project_id)
        if not image_path or image_path in seen:
            continue
        if len(merged) >= limit:
            if asset.get("primary_image_pin"):
                raise HTTPException(status_code=400, detail="Reduce the reference images to leave room for pinned asset images")
            continue
        merged.append(image_path)
        seen.add(image_path)
    return merged


@router.post("/video")
async def generate_shot_video(req: ShotVideoGenerateRequest):
    """Generate a video clip (take) for a shot using the selected video driver.

    Supports T2V, I2V (first/last frame), and R2V (subject/scene/motion/audio lock).
    The result is stored as a new take in shot.video_takes. The first take is
    auto-selected as video_clip_path; subsequent takes require explicit selection.
    """
    driver = get_video_driver(req.model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown video model: {req.model_id}")
    available_tiers = driver.get_info().resolution_tiers or ["native"]
    if req.resolution not in available_tiers:
        raise HTTPException(status_code=422, detail=f"Video model {req.model_id} does not support resolution tier {req.resolution!r}")

    shot = _find_shot(req.project_id, req.shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")

    try:
        req = restore_draft_request(req, shot)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Auto-pass previous shot's last frame as first_frame for continuity
    # (only if user didn't explicitly provide one and didn't opt out)
    effective_first_frame = req.first_frame_path
    continuity_warning = None
    effective_seed = req.seed
    if not effective_first_frame and not req.skip_continuity and shot.get("scene_id"):
        all_shots = _load_shots(req.project_id)
        scene_shots = [s for s in all_shots if s.get("scene_id") == shot.get("scene_id") and s["id"] != req.shot_id]
        scene_shots.sort(key=lambda s: s.get("sequence_order", 0))
        current_order = shot.get("sequence_order", 0)
        prev_shots = [s for s in scene_shots if s.get("sequence_order", 0) < current_order]
        prev_with_frame = [s for s in prev_shots if s.get("last_frame_path")]
        if prev_with_frame:
            prev_with_frame.sort(key=lambda s: s.get("sequence_order", 0), reverse=True)
            effective_first_frame = prev_with_frame[0]["last_frame_path"]
            print(f"[routes_shots] video: auto-using prev shot last frame as first_frame: {effective_first_frame}")
        elif prev_shots:
            # Previous shots exist but none have a completed video (no last_frame_path)
            prev_shots.sort(key=lambda s: s.get("sequence_order", 0), reverse=True)
            prev_shot = prev_shots[0]
            if not prev_shot.get("video_clip_path"):
                continuity_warning = f"Previous shot '{prev_shot.get('name', 'unnamed')}' has no completed video. Generate it first for visual continuity."
            else:
                continuity_warning = f"Previous shot '{prev_shot.get('name', 'unnamed')}' has a video but last frame was not extracted."
            print(f"[routes_shots] video: continuity warning — {continuity_warning}")

        # --- Seed continuity: carry seed forward from previous shot's video takes ---
        if effective_seed is None and prev_shots:
            prev_shots_sorted = sorted(prev_shots, key=lambda s: s.get("sequence_order", 0), reverse=True)
            for ps in prev_shots_sorted:
                takes = ps.get("video_takes", [])
                selected_take = next((t for t in takes if t.get("selected")), takes[0] if takes else None)
                if selected_take and selected_take.get("seed") is not None:
                    effective_seed = selected_take["seed"]
                    print(f"[routes_shots] video: seed continuity — reusing seed {effective_seed} from shot '{ps.get('name')}'")
                    break
            # Fallback: establishing shot's image generation recipe seed
            if effective_seed is None:
                est_recipe = prev_shots_sorted[-1].get("generation_recipe") or {}
                est_seed = est_recipe.get("seed") if isinstance(est_recipe, dict) else None
                if est_seed is not None:
                    effective_seed = est_seed
                    print(f"[routes_shots] video: seed continuity — using establishing shot recipe seed {est_seed}")

    # Auto-pass establishing frame as reference image for scene identity lock
    effective_ref_images = list(req.reference_image_paths or [])
    scene_obj = None
    if not req.skip_continuity and shot.get("scene_id"):
        scenes = _load_scenes(req.project_id)
        scene_obj = next((s for s in scenes if s["id"] == shot["scene_id"]), None)
        if scene_obj:
            est_frame = scene_obj.get("establishing_frame_path")
            if est_frame and est_frame not in effective_ref_images:
                effective_ref_images.insert(0, est_frame)
                print(f"[routes_shots] video: auto-adding establishing frame as ref image: {est_frame}")

    # Parse aspect ratio
    try:
        ar = AspectRatio(req.aspect_ratio)
    except ValueError:
        ar = AspectRatio.LANDSCAPE_16_9

    # Parse mode
    try:
        mode = VideoGenerationMode(req.mode)
    except ValueError:
        mode = VideoGenerationMode.T2V

    # Also pass establishing frame as reference for I2V mode (not just R2V)
    # so the model has scene/character identity even in I2V generation.
    if (not req.skip_continuity and shot.get("scene_id")
            and mode in (VideoGenerationMode.I2V, VideoGenerationMode.IA2V)
            and scene_obj):
        est_frame = scene_obj.get("establishing_frame_path")
        if est_frame and est_frame not in effective_ref_images:
            effective_ref_images.insert(0, est_frame)
            print(f"[routes_shots] video: I2V identity lock — adding establishing frame as ref: {est_frame}")

    # Append bound character/location/prop references after existing user and scene references.
    source_draft = next(
        (take for take in shot.get("video_takes", []) if take.get("id") == req.source_draft_take_id),
        None,
    )
    replaying_snapshot = bool(source_draft and isinstance(source_draft.get("generation_request"), dict))
    if not replaying_snapshot:
        video_asset_map = {a["id"]: a for a in _load_assets(req.project_id)}
        effective_ref_images = _append_bound_video_references(
            driver, shot, effective_ref_images, mode, video_asset_map, project_id=req.project_id,
        )

    # Build effective prompt (with override support)
    effective_prompt = req.prompt
    if req.prompt_override and req.prompt_override.strip():
        effective_prompt = req.prompt_override.strip()
        print(f"[routes_shots] video: using prompt override, skipping auto-compile")
    elif req.model_id == "minimax_h3":
        # For H3, parse dialogue tags
        effective_prompt = parse_dialogue_tags(req.prompt, shot.get("assets", []))

    # --- Prompt prefix continuity: prepend scene context + character names ---
    # This ensures all video shots in the same scene share visual identity
    # (location, time of day, mood, lighting, characters) even if the user's
    # prompt is brief. Skipped when prompt_override is used or for H3 structured prompts.
    if not req.prompt_override and shot.get("scene_id") and scene_obj:
        context_parts = []
        scene_desc = scene_obj.get("description", "")
        if scene_desc:
            context_parts.append(scene_desc)
        # Time of day
        tod = scene_obj.get("time_of_day", "")
        if tod:
            tod_labels = {
                "dawn": "dawn light", "morning": "morning light", "day": "daytime",
                "golden_hour": "golden hour", "dusk": "dusk", "night": "nighttime",
                "interior": "interior setting",
            }
            tod_label = tod_labels.get(tod, tod.replace("_", " "))
            if tod_label not in effective_prompt.lower():
                context_parts.append(tod_label)
        # Mood
        mood = scene_obj.get("mood", "")
        if mood and mood != "neutral":
            mood_labels = {
                "tense": "tense atmosphere", "joyful": "joyful atmosphere",
                "melancholic": "melancholic atmosphere", "mysterious": "mysterious atmosphere",
                "action": "high energy", "romantic": "romantic atmosphere",
                "horror": "dark horror atmosphere",
            }
            mood_label = mood_labels.get(mood, f"{mood} mood")
            if mood_label not in effective_prompt.lower():
                context_parts.append(mood_label)
        # Lighting
        lighting = scene_obj.get("lighting", "")
        if lighting and lighting != "natural":
            lighting_labels = {
                "low_key": "low-key lighting", "high_key": "high-key lighting",
                "rembrandt": "Rembrandt lighting", "split": "split lighting",
                "backlit": "backlit lighting", "practical": "practical lighting",
                "chiaroscuro": "chiaroscuro lighting", "golden_hour": "golden hour lighting",
                "blue_hour": "blue hour lighting", "neon": "neon lighting",
                "moonlight": "moonlight",
            }
            light_label = lighting_labels.get(lighting, lighting.replace("_", " "))
            if light_label not in effective_prompt.lower():
                context_parts.append(light_label)
        # Character names from shot assets
        for a in shot.get("assets", []):
            role = a.get("asset_type", a.get("role", ""))
            name = a.get("asset_name", "")
            if role == "character" and name and name.lower() not in effective_prompt.lower():
                context_parts.append(f"featuring {name}")

        if context_parts:
            prefix = ", ".join(context_parts)
            effective_prompt = f"{prefix}. {effective_prompt}"
            print(f"[routes_shots] video: prompt prefix continuity — added {len(context_parts)} context elements")

    if effective_seed is None:
        effective_seed = random.randrange(2**32)

    gen_req = VideoGenerationRequest(
        prompt=effective_prompt,
        negative_prompt=req.negative_prompt,
        mode=mode,
        duration_seconds=req.duration_seconds,
        aspect_ratio=ar,
        resolution="fast" if req.resolution == "fast" else "720p",
        seed=effective_seed,
        first_frame_path=effective_first_frame,
        last_frame_path=req.last_frame_path,
        reference_image_paths=effective_ref_images,
        reference_video_path=req.reference_video_path,
        reference_audio_path=req.reference_audio_path,
        camera_movement=req.camera_movement,
        extra_params=req.extra_params or {},
    )

    submitted_at = now_iso()
    info = driver.get_info()
    estimate = estimate_resource(
        model_id=req.model_id,
        modality="video",
        duration_seconds=req.duration_seconds,
        resolution_tier=req.resolution,
        reference_count=(
            len(effective_ref_images)
            + int(bool(req.reference_video_path))
            + int(bool(req.reference_audio_path))
        ),
        steps=(req.extra_params or {}).get("steps"),
        **driver_estimate_options(info, req.model_id),
    )
    response = await driver.generate(gen_req)
    response.metadata = attach_estimate_metadata(
        response.metadata,
        estimate,
        submitted_at=submitted_at,
        status=response.status.value,
    )

    if response.status == GenerationStatus.FAILED:
        return response.model_dump()

    # Create a take ID and track the job for later persistence
    take_id = str(uuid.uuid4())[:8]
    await _register_video_job(response.job_id, {
        "shot_id": req.shot_id,
        "project_id": req.project_id,
        "model_id": req.model_id,
        "take_id": take_id,
            "resource_estimate": response.metadata["resource_estimate"],
            "submitted_at": submitted_at,
        "request": {
            **req.model_dump(),
            "seed": effective_seed,
            "resolved_reference_image_paths": effective_ref_images,
            "generation_request": {
                **req.model_dump(mode="json"),
                "prompt": effective_prompt,
                "mode": mode.value,
                "aspect_ratio": ar.value,
                "seed": effective_seed,
                "first_frame_path": effective_first_frame,
                "reference_image_paths": effective_ref_images,
                    "resource_estimate": response.metadata["resource_estimate"],
            },
        },
    })

    return {
        **response.model_dump(),
        "take_id": take_id,
        "shot_id": req.shot_id,
        "continuity_warning": continuity_warning,
    }


def _should_select_new_take(takes: list, request_data: dict) -> bool:
    if not takes:
        return True
    if request_data.get("resolution", "native") == "fast":
        return False
    return any(take.get("resolution") == "fast" and take.get("approved_for_final") for take in takes)


@router.get("/video/status/{job_id}")
async def check_video_status(job_id: str, model_id: str = "fal_seedance_2_5"):
    """Check the status of a video generation job.

    When the job completes, the video is downloaded to the Vault and stored as a
    new take in the shot's video_takes list. The first take is auto-selected.
    """
    driver = get_video_driver(model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown model: {model_id}")

    response = await driver.check_status(job_id)
    job_info = await _get_video_job(job_id)
    if job_info:
        estimate_data = job_info.get("resource_estimate") or (job_info.get("request") or {}).get("resource_estimate")
        if isinstance(estimate_data, dict):
            try:
                estimate = ResourceEstimate.model_validate(estimate_data)
                response.metadata = attach_estimate_metadata(
                    response.metadata,
                    estimate,
                    submitted_at=estimate_data.get("submitted_at") or job_info.get("submitted_at") or now_iso(),
                    status=response.status.value,
                )
            except Exception:
                pass

    if response.status == GenerationStatus.FAILED and job_info:
        _persist_video_job_ledger(
            job_id,
            job_info,
            "failed",
            error=response.error_message or "Video generation failed",
            result=response.model_dump(),
        )
        await _remove_video_job(job_id, job_info.get("project_id"))

    # If completed, persist the take to the shot
    if response.status == GenerationStatus.COMPLETED and response.video_url:
      try:
        if job_info:
            shot_id = job_info["shot_id"]
            project_id = job_info["project_id"]
            take_id = job_info["take_id"]
            req_data = job_info["request"]

            # Download to vault
            local_path = await _download_video_to_vault(
                project_id, shot_id, response.video_url, take_id
            )

            # Load shot and append take
            async with _vault_write_lock():
                shots = _load_shots(project_id)
                shot = next((s for s in shots if s["id"] == shot_id), None)
                if shot:
                    takes = shot.get("video_takes", [])
                    # Skip if take already persisted (re-poll after completion)
                    if any(t.get("id") == take_id for t in takes):
                        print(f"[routes_shots] take {take_id} already persisted, skipping")
                    else:
                        select_new_take = _should_select_new_take(takes, req_data)
                        if select_new_take:
                            for existing_take in takes:
                                existing_take["selected"] = False
                        new_take = {
                            "id": take_id,
                            "path": local_path,
                            "seed": req_data.get("seed"),
                            "prompt": req_data.get("prompt"),
                            "negative_prompt": req_data.get("negative_prompt"),
                            "model_id": req_data.get("model_id"),
                            "camera_movement": req_data.get("camera_movement"),
                            "mode": req_data.get("mode"),
                            "resolution": req_data.get("resolution", "native"),
                            "reference_image_paths": req_data.get("resolved_reference_image_paths", req_data.get("reference_image_paths", [])),
                            "generation_request": redact_sensitive(req_data.get("generation_request")),
                            "source_draft_take_id": req_data.get("source_draft_take_id"),
                            "created_at": datetime.utcnow().isoformat(),
                            "selected": select_new_take,
                        }
                        takes.append(new_take)
                        shot["video_takes"] = takes

                        # Select the first take, or promote a native take after preview approval.
                        if new_take["selected"]:
                            shot["video_clip_path"] = local_path
                            shot["status"] = ShotStatus.VIDEO_GENERATED.value

                        # Extract last frame for continuity chain
                        shot_folder = _shot_dir(project_id, shot_id)
                        last_frame_path = shot_folder / "last_frame.png"
                        if await asyncio.to_thread(_extract_last_frame, local_path, last_frame_path):
                            shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot_id}/last_frame.png"
                            print(f"[routes_shots] extracted last frame for shot {shot_id}: {shot['last_frame_path']}")
                        else:
                            print(f"[routes_shots] failed to extract last frame for shot {shot_id}")

                        # Extract first frame as storyboard image if shot has no frame_image_path
                        if not shot.get("frame_image_path"):
                            first_frame_path = shot_folder / "first_frame.png"
                            if await asyncio.to_thread(_extract_first_frame, local_path, first_frame_path):
                                shot["frame_image_path"] = f"/assets/{project_id}/shots/{shot_id}/first_frame.png"
                                print(f"[routes_shots] extracted first frame as storyboard image for shot {shot_id}: {shot['frame_image_path']}")
                            else:
                                print(f"[routes_shots] failed to extract first frame for shot {shot_id}")

                        # Handle retake: splice new segment back into original video
                        if job_info.get("is_retake"):
                            original_path = job_info["original_video_path"]
                            start_sec = job_info["start_seconds"]
                            end_sec = job_info["end_seconds"]
                            spliced_path = shot_folder / f"take_{take_id}_spliced.mp4"
                            if await asyncio.to_thread(_splice_video, original_path, local_path, start_sec, end_sec, spliced_path):
                                spliced_url = f"/assets/{project_id}/shots/{shot_id}/take_{take_id}_spliced.mp4"
                                new_take["path"] = spliced_url
                                new_take["retake_of"] = original_path
                                new_take["retake_range"] = [start_sec, end_sec]
                                print(f"[routes_shots] retake spliced into {spliced_url}")
                            else:
                                print(f"[routes_shots] retake splice failed, keeping unspliced segment")

                        shot["updated_at"] = datetime.utcnow().isoformat()
                        _save_shots(project_id, shots)

            # Remove durable tracking only after the shot update has completed.
            _persist_video_job_ledger(
                job_id,
                job_info,
                "completed",
                result={**response.model_dump(), "take_id": take_id, "path": local_path},
            )
            await _remove_video_job(job_id, project_id)

            # Override video_url with the local vault path so the frontend
            # can play it from our backend instead of the raw ComfyUI URL
            if local_path:
                response.video_url = local_path
      except Exception as e:
        import traceback
        print(f"[routes_shots] error persisting video take: {e}")
        traceback.print_exc()
        if job_info:
            _persist_video_job_ledger(job_id, job_info, "failed", error=str(e), result=response.model_dump())

    elif job_info:
        _persist_video_job_ledger(job_id, job_info, response.status.value, result=response.model_dump())

    return response.model_dump()


@router.post("/video/take/select")
async def select_video_take(project_id: str, shot_id: str, take_id: str):
    """Select a specific take as the shot's active video clip.

    Updates shot.video_clip_path to the selected take's path and marks it as selected.
    """
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((s for s in shots if s["id"] == shot_id), None)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")

        takes = shot.get("video_takes", [])
        selected_take = next((t for t in takes if t["id"] == take_id), None)
        if not selected_take:
            raise HTTPException(status_code=404, detail="Take not found")

        for t in takes:
            t["selected"] = (t["id"] == take_id)

        shot["video_clip_path"] = selected_take["path"]
        shot["video_takes"] = takes
        shot["status"] = ShotStatus.VIDEO_GENERATED.value

        # Re-extract last frame from the newly selected take so the continuity
        # chain uses the correct ending frame for subsequent shots.
        shot_folder = _shot_dir(project_id, shot_id)
        last_frame_path = shot_folder / "last_frame.png"
        if await asyncio.to_thread(_extract_last_frame, selected_take["path"], last_frame_path):
            shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot_id}/last_frame.png"
            print(f"[routes_shots] re-extracted last frame for shot {shot_id} from take {take_id}")
        else:
            print(f"[routes_shots] failed to re-extract last frame for shot {shot_id} from take {take_id}")

        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

    return {"status": "selected", "take_id": take_id, "video_clip_path": selected_take["path"]}


@router.post("/video/take/approval")
async def set_video_take_approval(project_id: str, shot_id: str, take_id: str, approved_for_final: bool):
    """Approve or revoke a fast draft for native-resolution rendering."""
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((item for item in shots if item["id"] == shot_id), None)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        take = next((item for item in shot.get("video_takes", []) if item.get("id") == take_id), None)
        if not take:
            raise HTTPException(status_code=404, detail="Take not found")
        if take.get("resolution") != "fast":
            raise HTTPException(status_code=422, detail="Only fast draft takes can be approved for native rendering")
        take["approved_for_final"] = approved_for_final
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)
    return {"status": "updated", "take_id": take_id, "approved_for_final": approved_for_final}


# =============================================================================
# Retake Mode - Regenerate a portion of a video and splice it back
# =============================================================================

def _splice_video(original_path: str, new_segment_path: str, start_sec: float, end_sec: str, output_path: Path) -> bool:
    """Splice a new video segment into an original video, replacing the marked range.

    Uses ffmpeg to: extract [0, start) from original, concat with new segment,
    concat with [end, duration) from original.
    """
    # Resolve /assets/... URLs to local paths
    original_path = _resolve_asset_path(original_path)
    if not original_path:
        return False
    new_segment_path = _resolve_asset_path(new_segment_path)
    if not new_segment_path:
        return False

    temp_dir = output_path.parent / f"retake_temp_{output_path.stem}"
    temp_dir.mkdir(exist_ok=True)

    try:
        # Part 1: before the retake range
        part1 = temp_dir / "part1.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", "0", "-to", str(start_sec), "-i", original_path,
             "-c", "copy", str(part1)],
            capture_output=True, text=True, timeout=30,
        )

        # Part 2: the new segment (already a file)
        part2 = new_segment_path

        # Part 3: after the retake range
        part3 = temp_dir / "part3.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(end_sec), "-i", original_path,
             "-c", "copy", str(part3)],
            capture_output=True, text=True, timeout=30,
        )

        # Concat all three parts
        concat_list = temp_dir / "concat.txt"
        concat_lines = []
        if part1.exists():
            concat_lines.append(f"file '{part1}'")
        concat_lines.append(f"file '{part2}'")
        if part3.exists():
            concat_lines.append(f"file '{part3}'")
        concat_list.write_text("\n".join(concat_lines))

        result = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
             "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(output_path)],
            capture_output=True, text=True, timeout=120,
        )

        shutil.rmtree(temp_dir, ignore_errors=True)
        return result.returncode == 0 and output_path.exists()
    except Exception as e:
        print(f"[routes_shots] retake splice error: {e}")
        shutil.rmtree(temp_dir, ignore_errors=True)
        return False


@router.post("/retake")
async def generate_retake(
    project_id: str,
    shot_id: str,
    start_seconds: float,
    end_seconds: float,
    prompt: str,
    model_id: str = "minimax_h3",
    seed: Optional[int] = None,
    extra_params: Optional[str] = None,
):
    """Regenerate a portion of a shot's video and splice it back.

    1. Extract the frame at start_seconds as first_frame anchor.
    2. Extract the frame at end_seconds as last_frame anchor.
    3. Generate a new video segment with the given prompt.
    4. Splice the new segment back into the original video.
    5. Save as a new take with retake_of metadata.
    """
    shot = _find_shot(project_id, shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")

    video_path = shot.get("video_clip_path")
    if not video_path:
        raise HTTPException(status_code=400, detail="Shot has no video to retake")

    driver = get_video_driver(model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown video model: {model_id}")

    shot_folder = _shot_dir(project_id, shot_id)

    # Extract anchor frames
    import subprocess
    anchor_start = shot_folder / "retake_anchor_start.png"
    anchor_end = shot_folder / "retake_anchor_end.png"

    orig_local = video_path
    if video_path.startswith("/assets/"):
        orig_local = str(VAULT_DIR / video_path[len("/assets/"):])

    await asyncio.to_thread(
        subprocess.run,
        ["ffmpeg", "-y", "-ss", str(start_seconds), "-i", orig_local,
         "-frames:v", "1", "-q:v", "2", str(anchor_start)],
        capture_output=True, text=True, timeout=15,
    )
    await asyncio.to_thread(
        subprocess.run,
        ["ffmpeg", "-y", "-ss", str(end_seconds), "-i", orig_local,
         "-frames:v", "1", "-q:v", "2", str(anchor_end)],
        capture_output=True, text=True, timeout=15,
    )

    anchor_start_url = f"/assets/{project_id}/shots/{shot_id}/retake_anchor_start.png"
    anchor_end_url = f"/assets/{project_id}/shots/{shot_id}/retake_anchor_end.png"

    duration = end_seconds - start_seconds

    # Parse extra_params (e.g. loras)
    parsed_extra: dict = {}
    if extra_params:
        try:
            parsed_extra = json.loads(extra_params)
        except (json.JSONDecodeError, TypeError):
            parsed_extra = {}

    try:
        ar = AspectRatio("16:9")
    except ValueError:
        ar = AspectRatio.LANDSCAPE_16_9

    gen_req = VideoGenerationRequest(
        prompt=prompt,
        mode=VideoGenerationMode.I2V,
        duration_seconds=max(1.0, duration),
        aspect_ratio=ar,
        seed=seed,
        first_frame_path=anchor_start_url,
        last_frame_path=anchor_end_url,
        extra_params=parsed_extra,
    )

    response = await driver.generate(gen_req)

    if response.status == GenerationStatus.FAILED:
        return response.model_dump()

    take_id = f"retake_{str(uuid.uuid4())[:8]}"
    await _register_video_job(response.job_id, {
        "shot_id": shot_id,
        "project_id": project_id,
        "model_id": model_id,
        "take_id": take_id,
        "request": {"prompt": prompt, "seed": seed, "model_id": model_id, "mode": "i2v"},
        "is_retake": True,
        "original_video_path": video_path,
        "start_seconds": start_seconds,
        "end_seconds": end_seconds,
    })

    return {
        **response.model_dump(),
        "take_id": take_id,
        "shot_id": shot_id,
        "is_retake": True,
    }


@router.post("/video/cleanup")
async def cleanup_stale_video_refs(project_id: str):
    """Remove video take references for files that no longer exist on disk.

    For each shot, checks every take's file path. Removes takes whose MP4 is
    missing. If the active video_clip_path points to a missing file, clears it
    and promotes a remaining take (or resets status if none survive).
    """
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        cleaned = 0

        for shot in shots:
            takes = shot.get("video_takes", [])
            if not takes:
                continue

            surviving = []
            for take in takes:
                path = take.get("path", "")
                if path and path.startswith("/assets/"):
                    local_file = VAULT_DIR / path[len("/assets/"):]
                    if local_file.exists():
                        surviving.append(take)
                    else:
                        cleaned += 1
                        print(f"[cleanup] removing stale take {take.get('id')} from shot {shot['id']}")
                else:
                    surviving.append(take)

            if len(surviving) == len(takes):
                # Check if active video_clip_path still exists
                vcp = shot.get("video_clip_path", "")
                if vcp and vcp.startswith("/assets/"):
                    vcp_file = VAULT_DIR / vcp[len("/assets/"):]
                    if not vcp_file.exists():
                        shot["video_clip_path"] = None
                        shot["status"] = ShotStatus.PLANNED.value
                        shot["last_frame_path"] = None
                        cleaned += 1
                        print(f"[cleanup] cleared missing video_clip_path for shot {shot['id']}")
                continue

            # Some takes were removed
            if surviving:
                # Ensure one take is selected
                has_selected = any(t.get("selected") for t in surviving)
                if not has_selected:
                    surviving[-1]["selected"] = True
                shot["video_takes"] = surviving
                shot["video_clip_path"] = surviving[-1]["path"]
                # Re-extract last frame from new active take
                shot_folder = _shot_dir(project_id, shot["id"])
                last_frame_path = shot_folder / "last_frame.png"
                if await asyncio.to_thread(_extract_last_frame, surviving[-1]["path"], last_frame_path):
                    shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot['id']}/last_frame.png"
                else:
                    shot["last_frame_path"] = None
            else:
                # All takes gone
                shot["video_takes"] = []
                shot["video_clip_path"] = None
                shot["last_frame_path"] = None
                shot["status"] = ShotStatus.PLANNED.value

        _save_shots(project_id, shots)
    return {"status": "ok", "cleaned": cleaned}


# =============================================================================
# Long Take — Keyframe interpolation for continuous shots >15s
# =============================================================================

def _resolve_asset_path(path: str) -> Optional[str]:
    """Resolve a /assets/... URL or local path to a filesystem path.

    Returns the local path if it exists, None otherwise.
    Shared by _concat_videos, _splice_video, and _extract_last_frame.
    """
    if path.startswith("/assets/"):
        local = VAULT_DIR / path[len("/assets/"):]
        return str(local) if local.exists() else None
    p = Path(path)
    return str(p) if p.exists() else None


def _concat_videos(segment_paths: List[str], output_path: Path) -> bool:
    """Concatenate video segments into one using ffmpeg concat demuxer.

    All segments should have the same resolution, fps, and codec.
    Works with 1+ segments (single segment is just a re-encode/copy).
    """
    if len(segment_paths) < 1:
        return False

    # Single segment: just copy/re-encode
    if len(segment_paths) == 1:
        resolved = _resolve_asset_path(segment_paths[0])
        if not resolved:
            print(f"[long-take] concat: segment file not found: {segment_paths[0]}")
            return False
        result = subprocess.run(
            ["ffmpeg", "-y", "-i", resolved,
             "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(output_path)],
            capture_output=True, text=True, timeout=300,
        )
        if result.returncode != 0:
            print(f"[long-take] single-segment re-encode failed: {result.stderr[-500:]}")
            return False
        return output_path.exists()

    temp_dir = output_path.parent / f"concat_temp_{output_path.stem}"
    temp_dir.mkdir(exist_ok=True)

    try:
        concat_list = temp_dir / "concat.txt"
        lines = []
        for sp in segment_paths:
            resolved = _resolve_asset_path(sp)
            if not resolved:
                print(f"[long-take] concat: segment file not found: {sp}")
                return False
            lines.append(f"file '{resolved}'")
        concat_list.write_text("\n".join(lines))

        result = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
             "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(output_path)],
            capture_output=True, text=True, timeout=300,
        )

        if result.returncode != 0:
            print(f"[long-take] concat failed: {result.stderr[-500:]}")
            return False

        shutil.rmtree(temp_dir, ignore_errors=True)
        return output_path.exists()
    except Exception as e:
        print(f"[long-take] concat error: {e}")
        shutil.rmtree(temp_dir, ignore_errors=True)
        return False


# Long-take jobs contain the provider segment ID and the checkpoint needed
# to continue the sequence. Store snapshots outside the public asset vault.
LONG_TAKE_STATE_DIR = Path(__file__).resolve().parent.parent / ".state" / "long_take_jobs"
_long_take_jobs: Dict[str, dict] = {}
_long_take_status_locks: Dict[str, asyncio.Lock] = {}


def _long_take_job_file(job_id: str) -> Path:
    job_key = hashlib.sha256(job_id.encode("utf-8")).hexdigest()
    return LONG_TAKE_STATE_DIR / f"{job_key}.json"


def _read_persisted_long_take_job(job_id: str) -> Optional[dict]:
    try:
        with _long_take_job_file(job_id).open("r", encoding="utf-8") as file:
            value = json.load(file)
        if isinstance(value, dict) and value.get("version") == 1 and isinstance(value.get("job"), dict):
            return value["job"]
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _write_persisted_long_take_job(job_id: str, job: dict) -> None:
    path = _long_take_job_file(job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(redact_sensitive({"version": 1, "job": job}), file, indent=2, default=str)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


async def _persist_long_take_job(job_id: str, job: dict) -> None:
    _long_take_jobs[job_id] = job
    try:
        await asyncio.to_thread(_write_persisted_long_take_job, job_id, job)
        request_snapshot = {
            key: job.get(key)
            for key in (
                "project_id", "shot_id", "model_id", "prompt", "negative_prompt",
                "segment_duration", "total_duration", "aspect_ratio",
                "camera_movement", "base_seed", "reference_image_paths",
            )
        }
        await asyncio.to_thread(
            upsert_job,
            "long_take",
            job_id,
            project_id=job.get("project_id"),
            status=str(job.get("status") or "unknown"),
            request_snapshot=request_snapshot,
            state=job,
            error=job.get("error"),
        )
    except Exception as exc:
        print(f"[long-take] could not persist job state: {type(exc).__name__}")


async def _load_long_take_job(job_id: str) -> Optional[dict]:
    job = _long_take_jobs.get(job_id)
    if job:
        return job
    job = await asyncio.to_thread(_read_persisted_long_take_job, job_id)
    if job:
        _long_take_jobs[job_id] = job
    return job


async def _remove_long_take_job(job_id: str) -> None:
    try:
        await asyncio.to_thread(_long_take_job_file(job_id).unlink, missing_ok=True)
    except OSError as exc:
        print(f"[long-take] could not remove persisted job state: {type(exc).__name__}")
    _long_take_jobs.pop(job_id, None)


@router.post("/long-take")
async def generate_long_take(req: LongTakeRequest):
    """Generate a long take via keyframe interpolation.

    Splits the keyframes into pairs and generates a FLF2V segment for each pair.
    Each segment uses keyframe[i] as first_frame and keyframe[i+1] as last_frame.
    After all segments complete, they are stitched together with ffmpeg.

    Returns a job_id that can be polled via /long-take/status/{job_id}.
    """
    driver = get_video_driver(req.model_id)
    if not driver:
        raise HTTPException(status_code=400, detail=f"Unknown video model: {req.model_id}")

    # Check model supports first+last frame (FLF2V)
    caps = driver.get_info()
    if "first_last_frame" not in (caps.supported_features or []):
        raise HTTPException(
            status_code=400,
            detail=f"Model {req.model_id} does not support first+last frame interpolation. Use LTX 2.3 or similar."
        )

    # Validate segment duration against model's max
    if req.segment_duration > caps.max_duration_seconds:
        raise HTTPException(
            status_code=400,
            detail=f"Segment duration {req.segment_duration}s exceeds model {req.model_id} max of {caps.max_duration_seconds}s"
        )

    shot = _find_shot(req.project_id, req.shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")

    # Normalize keyframe arrays to the same length
    n_keyframes = max(len(req.keyframe_paths), len(req.keyframe_prompts))
    kf_paths = list(req.keyframe_paths) + [""] * (n_keyframes - len(req.keyframe_paths))
    kf_prompts = list(req.keyframe_prompts) + [""] * (n_keyframes - len(req.keyframe_prompts))

    # --- Scene continuity for Long Take ---
    # 1. Apply scene context prompt prefix (description, time of day, mood,
    #    lighting, character names) so all segments share visual identity —
    #    same logic as the regular video path.
    # 2. Inject the scene's establishing frame as the first keyframe image
    #    when the user hasn't provided one, so the long take starts from the
    #    scene's established composition. This happens before T2I
    #    identification so the injected frame doesn't trigger T2I generation.
    # 3. Auto-inject the establishing frame as a reference image for every
    #    segment (scene identity lock), matching the regular video path.
    effective_prompt = req.prompt
    effective_ref_images = list(req.reference_image_paths or [])
    if not req.skip_continuity and shot.get("scene_id"):
        scenes = _load_scenes(req.project_id)
        scene_obj = next((s for s in scenes if s["id"] == shot["scene_id"]), None)
        if scene_obj:
            effective_prompt = _build_scene_context_prefix(shot, scene_obj, req.prompt)
            if effective_prompt != req.prompt:
                print(f"[long-take] prompt prefix continuity — added scene context")
            est_frame = scene_obj.get("establishing_frame_path")
            if est_frame and n_keyframes > 0 and not kf_paths[0]:
                kf_paths[0] = est_frame
                print(f"[long-take] injected establishing frame as first keyframe: {est_frame}")
            # Scene identity lock: establishing frame as reference image for
            # every segment (same as the regular video path).
            if est_frame and est_frame not in effective_ref_images:
                effective_ref_images.insert(0, est_frame)
                print(f"[long-take] auto-adding establishing frame as ref image: {est_frame}")

    # Identify which keyframes need T2I generation (no image path)
    t2i_needed = [i for i in range(n_keyframes) if not kf_paths[i]]
    if t2i_needed:
        # Check that an image driver is available before starting the job
        image_driver = get_image_driver("flux2") or get_image_driver("qwen_image")
        if not image_driver:
            raise HTTPException(status_code=500, detail="No image driver available to generate keyframe images for prompt-only keyframes")

    # Build segment prompts now (don't need resolved paths yet for prompts)
    segments = []
    for i in range(n_keyframes - 1):
        kf_prompt = (kf_prompts[i + 1] or "").strip() if i + 1 < len(kf_prompts) else ""
        if kf_prompt and effective_prompt.strip():
            seg_prompt = f"{effective_prompt}. {kf_prompt}"
        elif kf_prompt:
            seg_prompt = kf_prompt
        else:
            seg_prompt = effective_prompt
        segments.append({
            "index": i,
            "first_frame": "",  # Will be filled after T2I
            "last_frame": "",   # Will be filled after T2I
            "prompt": seg_prompt,
        })

    total_duration = len(segments) * req.segment_duration
    print(f"[long-take] starting: {len(segments)} segments × {req.segment_duration}s = {total_duration}s total")
    if t2i_needed:
        print(f"[long-take] {len(t2i_needed)} keyframes need T2I generation: {t2i_needed}")

    base_seed = req.seed if req.seed is not None else int(time.time()) % (2**32)

    try:
        ar = AspectRatio(req.aspect_ratio)
    except ValueError:
        ar = AspectRatio.LANDSCAPE_16_9

    job_id = str(uuid.uuid4())[:12]
    take_id = str(uuid.uuid4())[:8]

    job = {
        "shot_id": req.shot_id,
        "project_id": req.project_id,
        "model_id": req.model_id,
        "take_id": take_id,
        "segments": segments,
        "segment_duration": req.segment_duration,
        "total_duration": total_duration,
        "prompt": effective_prompt,
        "negative_prompt": req.negative_prompt,
        "aspect_ratio": ar,
        "camera_movement": req.camera_movement,
        "extra_params": req.extra_params,
        "base_seed": base_seed,
        "reference_image_paths": effective_ref_images,
        "current_segment": 0,
        "segment_job_ids": [],
        "segment_video_urls": [],
        "segment_retries": {},
        "status": "preparing" if t2i_needed else "generating",
        "error": None,
        # T2I state
        "t2i_needed": t2i_needed,
        "t2i_current_idx": 0,
        "t2i_job_id": None,
        "t2i_resolved_paths": {str(i): kf_paths[i] for i in range(n_keyframes) if kf_paths[i]},
        "t2i_kf_prompts": kf_prompts,
        "t2i_aspect_ratio": req.aspect_ratio,
        "t2i_seed": base_seed,
    }
    await _persist_long_take_job(job_id, job)

    # If no T2I needed, resolve paths and start first segment immediately
    if not t2i_needed:
        for i, seg in enumerate(segments):
            seg["first_frame"] = kf_paths[i]
            seg["last_frame"] = kf_paths[i + 1]
        await _start_next_segment(job_id)

    return {
        "job_id": job_id,
        "take_id": take_id,
        "shot_id": req.shot_id,
        "total_segments": len(segments),
        "total_duration": total_duration,
        "status": job["status"],
    }


async def _start_next_segment(long_take_job_id: str):
    """Start generating the next segment in a long take chain."""
    job = _long_take_jobs.get(long_take_job_id)
    if not job:
        return

    seg_idx = job["current_segment"]
    segments = job["segments"]
    if seg_idx >= len(segments) or seg_idx < len(job.get("segment_job_ids", [])):
        return  # A segment is already active, or all segments have started.

    seg = segments[seg_idx]
    driver = get_video_driver(job["model_id"])
    if not driver:
        job["status"] = "failed"
        job["error"] = f"Driver {job['model_id']} not found"
        await _persist_long_take_job(long_take_job_id, job)
        return

    # Vary the seed on retries so a failed attempt isn't deterministically
    # repeated — the first attempt keeps the original seed exactly.
    retry_count = job.get("segment_retries", {}).get(str(seg_idx), 0)

    # Build the video generation request for this segment
    gen_req = VideoGenerationRequest(
        prompt=seg.get("prompt", job["prompt"]),
        negative_prompt=job["negative_prompt"],
        mode=VideoGenerationMode.I2V,
        duration_seconds=job["segment_duration"],
        aspect_ratio=job["aspect_ratio"],
        seed=job["base_seed"] + seg_idx + retry_count * 10000,
        first_frame_path=seg["first_frame"],
        last_frame_path=seg["last_frame"],
        reference_image_paths=job.get("reference_image_paths", []),
        camera_movement=job["camera_movement"],
        extra_params=job["extra_params"],
    )

    print(f"[long-take] generating segment {seg_idx + 1}/{len(segments)} (seed={gen_req.seed})")
    response = await driver.generate(gen_req)

    if response.status == GenerationStatus.FAILED:
        job["status"] = "failed"
        job["error"] = f"Segment {seg_idx + 1} failed: {response.error_message}"
        await _persist_long_take_job(long_take_job_id, job)
        return

    # Track the provider job ID so polling can resume after a backend restart.
    job["segment_job_ids"].append(response.job_id)
    await _persist_long_take_job(long_take_job_id, job)


async def _save_partial_long_take(job: dict, seg_idx: int) -> bool:
    """Stitch completed segments and idempotently store a partial take."""
    completed = job["segment_video_urls"]
    if not completed:
        job["error"] = "No completed segments are available for partial recovery."
        return False

    project_id = job["project_id"]
    shot_id = job["shot_id"]
    shot_folder = _shot_dir(project_id, shot_id)
    take_id = job["take_id"]
    final_path = shot_folder / f"take_{take_id}_longtake.mp4"

    if len(completed) >= 2:
        stitch_ok = await asyncio.to_thread(_concat_videos, completed, final_path)
    else:
        single_local = _resolve_asset_path(completed[0])
        if single_local and Path(single_local).exists():
            await asyncio.to_thread(shutil.copy2, single_local, final_path)
            stitch_ok = True
        else:
            stitch_ok = False

    if not stitch_ok:
        job["error"] = f"Segment {seg_idx + 1} failed after retry and stitching partial result also failed."
        return False

    final_url = f"/assets/{project_id}/shots/{shot_id}/take_{take_id}_longtake.mp4"
    job["final_video_url"] = final_url
    saved = False
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((item for item in shots if item["id"] == shot_id), None)
        if shot:
            takes = shot.get("video_takes", [])
            existing = next((take for take in takes if take.get("id") == take_id), None)
            if existing is None:
                new_take = {
                    "id": take_id,
                    "path": final_url,
                    "seed": job["base_seed"],
                    "prompt": job["prompt"],
                    "negative_prompt": job["negative_prompt"],
                    "model_id": job["model_id"],
                    "camera_movement": job["camera_movement"],
                    "mode": "long_take",
                    "segment_count": len(completed),
                    "total_segments": len(job["segments"]),
                    "total_duration": len(completed) * job["segment_duration"],
                    "partial": True,
                    "segment_prompts": [segment["prompt"] for segment in job["segments"][:len(completed)]],
                    "keyframe_paths": [segment["first_frame"] for segment in job["segments"][:len(completed)]] + [job["segments"][len(completed) - 1]["last_frame"]],
                    "created_at": datetime.utcnow().isoformat(),
                    "selected": len(takes) == 0,
                }
                takes.append(new_take)
            shot["video_takes"] = takes
            if len(takes) == 1:
                shot["video_clip_path"] = final_url
                shot["status"] = ShotStatus.VIDEO_GENERATED.value
            last_frame_path = shot_folder / "last_frame.png"
            if await asyncio.to_thread(_extract_last_frame, final_url, last_frame_path):
                shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot_id}/last_frame.png"
            shot["updated_at"] = datetime.utcnow().isoformat()
            _save_shots(project_id, shots)
            saved = True

    if not saved:
        job["error"] = "The shot was not found while saving the partial take."
    return saved


async def _finalize_long_take(job: dict) -> bool:
    """Finish stitching and persist the completed take idempotently."""
    segment_urls = job.get("segment_video_urls", [])
    if not segment_urls:
        job["status"] = "failed"
        job["error"] = "No completed segments are available to stitch."
        return False

    project_id = job["project_id"]
    shot_id = job["shot_id"]
    shot_folder = _shot_dir(project_id, shot_id)
    take_id = job["take_id"]
    final_path = shot_folder / f"take_{take_id}_longtake.mp4"
    stitch_ok = await asyncio.to_thread(_concat_videos, segment_urls, final_path)
    if not stitch_ok:
        job["status"] = "failed"
        job["error"] = "ffmpeg stitching failed"
        return False

    final_url = f"/assets/{project_id}/shots/{shot_id}/take_{take_id}_longtake.mp4"
    job["final_video_url"] = final_url
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = next((item for item in shots if item["id"] == shot_id), None)
        if not shot:
            job["status"] = "failed"
            job["error"] = "The shot was not found while saving the completed take."
            return False

        takes = shot.get("video_takes", [])
        existing = next((take for take in takes if take.get("id") == take_id), None)
        if existing is None:
            new_take = {
                "id": take_id,
                "path": final_url,
                "seed": job["base_seed"],
                "prompt": job["prompt"],
                "negative_prompt": job["negative_prompt"],
                "model_id": job["model_id"],
                "camera_movement": job["camera_movement"],
                "mode": "long_take",
                "segment_count": len(segment_urls),
                "total_duration": job["total_duration"],
                "segment_prompts": [segment["prompt"] for segment in job["segments"]],
                "keyframe_paths": [segment["first_frame"] for segment in job["segments"]] + [job["segments"][-1]["last_frame"]],
                "created_at": datetime.utcnow().isoformat(),
                "selected": len(takes) == 0,
            }
            takes.append(new_take)
        shot["video_takes"] = takes
        if len(takes) == 1:
            shot["video_clip_path"] = final_url
            shot["status"] = ShotStatus.VIDEO_GENERATED.value
        last_frame_path = shot_folder / "last_frame.png"
        if await asyncio.to_thread(_extract_last_frame, final_url, last_frame_path):
            shot["last_frame_path"] = f"/assets/{project_id}/shots/{shot_id}/last_frame.png"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)

    job["status"] = "completed"
    job["error"] = None
    return True


@router.get("/long-take/status/{job_id}")
async def check_long_take_status(job_id: str):
    lock = _long_take_status_locks.setdefault(job_id, asyncio.Lock())
    async with lock:
        return await _check_long_take_status_locked(job_id)


async def _deliver_long_take_terminal(job_id: str, job: dict) -> dict:
    job["terminal_deliveries"] = job.get("terminal_deliveries", 0) + 1
    if job["terminal_deliveries"] >= 2:
        await _remove_long_take_job(job_id)
    else:
        await _persist_long_take_job(job_id, job)

    progress = {"current": job.get("current_segment", 0), "total": len(job.get("segments", []))}
    if job["status"] == "failed":
        return {"status": "failed", "error": job.get("error"), "progress": progress}
    if job["status"] == "completed":
        return {
            "status": "completed",
            "video_url": job.get("final_video_url"),
            "take_id": job["take_id"],
            "shot_id": job["shot_id"],
            "progress": {"current": len(job["segments"]), "total": len(job["segments"])},
        }
    result = {
        "status": "partial_failure",
        "error": job.get("error"),
        "video_url": job.get("final_video_url"),
        "take_id": job["take_id"],
        "shot_id": job["shot_id"],
        "progress": progress,
    }
    return result


async def _check_long_take_status_locked(job_id: str):
    """Resume preparation, segment generation, retries, and stitching from disk."""
    job = await _load_long_take_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Long take job not found")

    # Recover idempotent finalization stages before delivering terminal results.
    if job.get("status") == "stitching":
        await _finalize_long_take(job)
        await _persist_long_take_job(job_id, job)
    elif job.get("status") == "partial_saving":
        seg_idx = max(0, min(job.get("current_segment", 1) - 1, len(job.get("segments", [])) - 1))
        saved = await _save_partial_long_take(job, seg_idx)
        job["status"] = "partial_failure" if saved else "failed"
        await _persist_long_take_job(job_id, job)

    if job.get("status") in ("completed", "failed", "partial_failure"):
        return await _deliver_long_take_terminal(job_id, job)

    # Handle T2I preparation for prompt-only keyframes.
    if job["status"] == "preparing":
        t2i_needed = job.get("t2i_needed", [])
        t2i_idx = job.get("t2i_current_idx", 0)

        if t2i_idx >= len(t2i_needed):
            resolved = job.get("t2i_resolved_paths", {})
            for index, segment in enumerate(job["segments"]):
                segment["first_frame"] = resolved.get(str(index), segment.get("first_frame", ""))
                segment["last_frame"] = resolved.get(str(index + 1), segment.get("last_frame", ""))
            job["status"] = "generating"
            await _persist_long_take_job(job_id, job)
            await _start_next_segment(job_id)
            return {"status": job["status"], "progress": {"current": 0, "total": len(job["segments"])}, "error": job.get("error")}

        keyframe_index = t2i_needed[t2i_idx]
        keyframe_prompts = job.get("t2i_kf_prompts", [])
        keyframe_prompt = (keyframe_prompts[keyframe_index] if keyframe_index < len(keyframe_prompts) else "").strip()
        global_prompt = job["prompt"].strip()
        if keyframe_prompt and global_prompt:
            image_prompt = f"{global_prompt}. {keyframe_prompt}"
        elif keyframe_prompt:
            image_prompt = keyframe_prompt
        else:
            image_prompt = global_prompt

        print(f"[long-take] generating T2I image for keyframe {keyframe_index}: {image_prompt[:80]}...")
        try:
            image_driver = get_image_driver("flux2") or get_image_driver("qwen_image")
            if not image_driver:
                job["status"] = "failed"
                job["error"] = "No image driver available to generate keyframe images for prompt-only keyframes"
                await _persist_long_take_job(job_id, job)
                return {"status": "failed", "error": job["error"], "progress": {"current": 0, "total": len(job["segments"])}}

            from core.drivers.base import ImageGenerationRequest as ImgReq
            ar_map = {
                "16:9": (1024, 576), "9:16": (576, 1024),
                "1:1": (768, 768), "4:3": (1024, 768),
                "3:4": (768, 1024), "21:9": (1024, 440),
            }
            width, height = ar_map.get(job.get("t2i_aspect_ratio", "16:9"), (1024, 576))
            image_request = ImgReq(
                prompt=image_prompt,
                negative_prompt=job.get("negative_prompt"),
                width=width,
                height=height,
                seed=(job.get("t2i_seed") or int(time.time())) % (2**32) + keyframe_index,
            )
            image_response = await image_driver.generate(image_request)
            if not image_response.image_paths:
                job["status"] = "failed"
                job["error"] = f"Failed to generate T2I image for keyframe {keyframe_index}"
                await _persist_long_take_job(job_id, job)
                return {"status": "failed", "error": job["error"], "progress": {"current": 0, "total": len(job["segments"])}}
            resolved = job.get("t2i_resolved_paths", {})
            resolved[str(keyframe_index)] = image_response.image_paths[0]
            job["t2i_resolved_paths"] = resolved
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = f"T2I generation error for keyframe {keyframe_index}: {exc}"
            await _persist_long_take_job(job_id, job)
            return {"status": "failed", "error": job["error"], "progress": {"current": 0, "total": len(job["segments"])}}

        job["t2i_current_idx"] = t2i_idx + 1
        await _persist_long_take_job(job_id, job)
        return {
            "status": "preparing",
            "progress": {"current": 0, "total": len(job["segments"])},
            "t2i_progress": {"current": t2i_idx + 1, "total": len(t2i_needed)},
        }

    if job.get("status") != "generating":
        return {
            "status": job.get("status", "failed"),
            "progress": {"current": job.get("current_segment", 0), "total": len(job.get("segments", []))},
            "error": job.get("error"),
        }

    segment_index = job["current_segment"]
    segments = job["segments"]
    if segment_index >= len(segments):
        job["status"] = "stitching"
        await _persist_long_take_job(job_id, job)
        await _finalize_long_take(job)
        await _persist_long_take_job(job_id, job)
        result = {"status": job["status"], "progress": {"current": len(segments), "total": len(segments)}, "error": job.get("error")}
        if job["status"] == "completed":
            result.update({"video_url": job.get("final_video_url"), "take_id": job["take_id"], "shot_id": job["shot_id"]})
        return result

    segment_job_ids = job.get("segment_job_ids", [])
    if segment_index >= len(segment_job_ids):
        # A restart can occur after the prior segment checkpoint and before the
        # next provider submission. Re-submit only when this segment has no ID.
        await _start_next_segment(job_id)
        return {
            "status": job.get("status", "generating"),
            "progress": {"current": segment_index, "total": len(segments)},
            "error": job.get("error"),
        }

    driver = get_video_driver(job["model_id"])
    if not driver:
        job["status"] = "failed"
        job["error"] = f"Driver {job['model_id']} not found"
        await _persist_long_take_job(job_id, job)
        return {"status": "failed", "error": job["error"], "progress": {"current": segment_index, "total": len(segments)}}

    response = await driver.check_status(segment_job_ids[segment_index])
    if response.status == GenerationStatus.COMPLETED and response.video_url:
        project_id = job["project_id"]
        shot_id = job["shot_id"]
        local_path = await _download_video_to_vault(
            project_id, shot_id, response.video_url, f"lt_seg_{segment_index}"
        )
        segment_urls = job["segment_video_urls"]
        if len(segment_urls) == segment_index:
            segment_urls.append(local_path)
        elif len(segment_urls) > segment_index:
            segment_urls[segment_index] = local_path
        else:
            job["status"] = "failed"
            job["error"] = "Long-take checkpoint is missing an earlier segment result."
            await _persist_long_take_job(job_id, job)
            return {"status": "failed", "error": job["error"], "progress": {"current": segment_index, "total": len(segments)}}

        job["current_segment"] = segment_index + 1
        await _persist_long_take_job(job_id, job)
        if job["current_segment"] >= len(segments):
            job["status"] = "stitching"
            await _persist_long_take_job(job_id, job)
            await _finalize_long_take(job)
            await _persist_long_take_job(job_id, job)
        else:
            await _start_next_segment(job_id)

    elif response.status == GenerationStatus.FAILED:
        retries = job.get("segment_retries", {})
        retry_count = retries.get(str(segment_index), 0)
        if retry_count < 1:
            retries[str(segment_index)] = retry_count + 1
            job["segment_retries"] = retries
            if segment_index < len(job["segment_job_ids"]):
                job["segment_job_ids"].pop()
            await _persist_long_take_job(job_id, job)
            await _start_next_segment(job_id)
            if job["status"] == "failed":
                if job["segment_video_urls"]:
                    job["status"] = "partial_saving"
                    job["error"] = f"Segment {segment_index + 1} failed after retry: {job.get('error', 'unknown error')}. {len(job['segment_video_urls'])} of {len(segments)} segments completed."
                    await _persist_long_take_job(job_id, job)
                    saved = await _save_partial_long_take(job, segment_index)
                    job["status"] = "partial_failure" if saved else "failed"
                else:
                    job["error"] = job.get("error") or f"Segment {segment_index + 1} generation failed after retry."
                await _persist_long_take_job(job_id, job)
        elif job["segment_video_urls"]:
            job["status"] = "partial_saving"
            job["error"] = f"Segment {segment_index + 1} failed after retry. {len(job['segment_video_urls'])} of {len(segments)} segments completed."
            await _persist_long_take_job(job_id, job)
            saved = await _save_partial_long_take(job, segment_index)
            job["status"] = "partial_failure" if saved else "failed"
            await _persist_long_take_job(job_id, job)
        else:
            job["status"] = "failed"
            job["error"] = f"Segment {segment_index + 1} generation failed: {response.error_message}"
            await _persist_long_take_job(job_id, job)

    result = {
        "status": job["status"],
        "progress": {
            "current": min(job["current_segment"] + 1, len(segments)),
            "total": len(segments),
        },
        "error": job.get("error"),
    }
    if job["status"] == "partial_failure" and job.get("final_video_url"):
        result.update({"video_url": job["final_video_url"], "take_id": job["take_id"], "shot_id": job["shot_id"]})
    return result
