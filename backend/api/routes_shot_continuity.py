"""Read-only continuity analysis for adjacent storyboard shots.

The analyzer intentionally works on project metadata only.  It compares the
structured shot, scene, asset and world-card fields that are already stored in
the vault; it never opens or decodes generated images or videos.
"""

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

Severity = Literal["error", "warning"]
ContinuityCategory = Literal[
    "characters", "wardrobe", "location", "lighting", "gaze", "motion", "framing"
]


class ShotContinuityRequest(BaseModel):
    """Select the project shots to compare in sequence order."""

    shot_ids: Optional[List[str]] = Field(default=None, max_length=500)
    include_hidden: bool = False

    @field_validator("shot_ids")
    @classmethod
    def validate_shot_ids(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return None
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("shot_ids cannot contain empty values")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("shot_ids must be unique")
        return cleaned


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _load_list(path: Path, label: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read {label}: {exc}") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail=f"{label} must contain a list")
    return [item for item in payload if isinstance(item, dict)]


def _load_world_cards() -> list[dict]:
    path = VAULT_DIR / "world_cards.json"
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read world cards: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("cards"), list):
        payload = payload["cards"]
    return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []


def _recipe_params(shot: dict) -> dict:
    recipe = shot.get("generation_recipe")
    params = recipe.get("params") if isinstance(recipe, dict) else None
    return params if isinstance(params, dict) else {}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _scene_name(scene: Optional[dict], scene_id: Optional[str]) -> Optional[str]:
    if scene:
        return _text(scene.get("name") or scene.get("title")) or scene_id
    return scene_id


def _scene_order(scene: Optional[dict], fallback: int) -> int:
    value = _number(scene.get("sequence_order")) if scene else None
    return int(value) if value is not None else fallback


def _ordered_shots(shots: list[dict], scenes_by_id: dict[str, dict]) -> list[dict]:
    indexed = list(enumerate(shots))
    return [
        shot
        for _, shot in sorted(
            indexed,
            key=lambda item: (
                _scene_order(scenes_by_id.get(str(item[1].get("scene_id"))), 10**6),
                int(_number(item[1].get("sequence_order")) or item[0]),
                item[0],
            ),
        )
    ]


def _asset_bindings(shot: dict, assets_by_id: dict[str, dict]) -> list[dict]:
    bindings: list[dict] = []
    seen: set[str] = set()
    for field in ("assets", "screenplay_assets"):
        for binding in shot.get(field) or []:
            if not isinstance(binding, dict):
                continue
            asset_id = _text(binding.get("asset_id"))
            if asset_id and asset_id not in seen:
                seen.add(asset_id)
                bindings.append({"binding": binding, "asset": assets_by_id.get(asset_id, {})})
    for field in ("scene_asset_ids", "shot_asset_ids"):
        for asset_id in shot.get(field) or []:
            asset_id = _text(asset_id)
            if asset_id and asset_id not in seen:
                seen.add(asset_id)
                bindings.append({"binding": {"asset_id": asset_id}, "asset": assets_by_id.get(asset_id, {})})
    return bindings


def _asset_kind(item: dict) -> str:
    binding = item["binding"]
    asset = item["asset"]
    return str(
        binding.get("asset_type")
        or binding.get("type")
        or binding.get("role")
        or asset.get("type")
        or ""
    ).strip().lower()


def _asset_label(item: dict) -> str:
    binding = item["binding"]
    asset = item["asset"]
    return _text(binding.get("asset_name") or asset.get("name")) or _text(binding.get("asset_id")) or "未命名资产"


def _asset_id(item: dict) -> Optional[str]:
    return _text(item["binding"].get("asset_id") or item["asset"].get("id"))


def _asset_index(shot: dict, assets_by_id: dict[str, dict]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for item in _asset_bindings(shot, assets_by_id):
        kind = _asset_kind(item)
        if kind in {"character", "person", "actor"}:
            key = _asset_id(item) or _asset_label(item).lower()
            result[key] = {"id": _asset_id(item), "name": _asset_label(item), "item": item}
    return result


def _world_card_for(item: dict, cards_by_asset: dict[str, dict], cards_by_name: dict[str, dict]) -> Optional[dict]:
    asset_id = _asset_id(item)
    asset = item["asset"]
    return cards_by_asset.get(asset_id or "") or cards_by_name.get((_text(asset.get("name")) or "").lower())


def _wardrobe_value(shot: dict, item: dict, card: Optional[dict]) -> Optional[str]:
    binding = item["binding"]
    asset = item["asset"]
    params = _recipe_params(shot)
    values = [
        binding.get(key) for key in ("wardrobe_state", "wardrobe", "outfit", "costume", "clothing")
    ] + [
        asset.get(key) for key in ("wardrobe_state", "wardrobe", "outfit", "costume", "clothing")
    ]
    character_data = asset.get("character_data")
    if isinstance(character_data, dict):
        values.extend(character_data.get(key) for key in ("wardrobe_state", "wardrobe", "outfit", "costume", "clothing"))
    values.extend(params.get(key) for key in ("wardrobe_state", "wardrobe", "outfit", "costume", "clothing"))
    if card:
        values.extend(card.get(key) for key in ("selected_wardrobe_state", "wardrobe_state"))
    for value in values:
        if isinstance(value, dict):
            value = value.get("name") or value.get("id")
        result = _text(value)
        if result:
            return result
    return None


def _wardrobes(shot: dict, assets_by_id: dict[str, dict], cards_by_asset: dict[str, dict], cards_by_name: dict[str, dict]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for key, character in _asset_index(shot, assets_by_id).items():
        card = _world_card_for(character["item"], cards_by_asset, cards_by_name)
        result[key] = {
            "id": character["id"],
            "name": character["name"],
            "value": _wardrobe_value(shot, character["item"], card),
        }
    return result


def _shot_override(shot: dict, keys: tuple[str, ...]) -> Optional[Any]:
    params = _recipe_params(shot)
    for key in keys:
        value = params.get(key)
        if value is not None and value != "":
            return value
        value = shot.get(key)
        if value is not None and value != "":
            return value
    return None


def _location(shot: dict, scene: Optional[dict], assets_by_id: dict[str, dict]) -> Optional[str]:
    explicit = _shot_override(shot, ("location_id", "location", "scene_location", "place"))
    if isinstance(explicit, dict):
        explicit = explicit.get("id") or explicit.get("name")
    if _text(explicit):
        return _text(explicit)
    if scene:
        return _text(scene.get("screenplay_location") or scene.get("location") or scene.get("name"))
    location_assets = [
        _asset_label(item)
        for item in _asset_bindings(shot, assets_by_id)
        if _asset_kind(item) in {"location", "scene", "background"}
    ]
    return location_assets[0] if location_assets else None


def _lighting(shot: dict, scene: Optional[dict]) -> dict[str, Optional[str]]:
    params = _recipe_params(shot)
    return {
        key: _text(params.get(key) or shot.get(key) or (scene or {}).get(key))
        for key in ("time_of_day", "mood", "lighting")
    }


def _gaze(shot: dict) -> dict[str, Any]:
    params = _recipe_params(shot)
    direction = _shot_override(shot, ("gaze_direction", "look_direction", "eyeline", "view_direction"))
    camera_params = shot.get("camera_params") if isinstance(shot.get("camera_params"), dict) else {}
    angle = _number(params.get("horizontal_angle"))
    if angle is None:
        angle = _number(camera_params.get("rotation_y"))
    return {"direction": _text(direction), "horizontal_angle": angle}


def _motion(shot: dict) -> Optional[str]:
    params = _recipe_params(shot)
    value = params.get("camera_movement") or shot.get("camera_movement")
    if isinstance(value, dict):
        value = value.get("preset")
    return _text(value)


def _aspect_ratio(shot: dict) -> Optional[float]:
    params = _recipe_params(shot)
    width = _number(params.get("width") or shot.get("width"))
    height = _number(params.get("height") or shot.get("height"))
    if width and height and height > 0:
        return round(width / height, 6)
    value = _text(params.get("aspect_ratio") or shot.get("aspect_ratio"))
    if value and ":" in value:
        left, right = value.split(":", 1)
        left_number, right_number = _number(left), _number(right)
        if left_number and right_number and right_number > 0:
            return round(left_number / right_number, 6)
    return None


def _endpoint(shot: dict, scene: Optional[dict]) -> dict:
    return {
        "shot_id": _text(shot.get("id")) or "",
        "shot_name": _text(shot.get("name")) or _text(shot.get("id")) or "未命名镜头",
        "scene_id": _text(shot.get("scene_id")),
        "scene_name": _scene_name(scene, _text(shot.get("scene_id"))),
        "sequence_order": int(_number(shot.get("sequence_order")) or 0),
    }


def _add_issue(
    pair: dict,
    *,
    code: str,
    category: ContinuityCategory,
    message: str,
    suggestions: list[str],
    fields: list[str],
    severity: Severity = "warning",
) -> None:
    previous = pair["previous"]
    current = pair["current"]
    issue = {
        "code": code,
        "severity": severity,
        "category": category,
        "message": message,
        "suggestions": suggestions,
        "fields": fields,
        "previous_shot_id": previous["shot_id"],
        "current_shot_id": current["shot_id"],
        "previous_shot_name": previous["shot_name"],
        "current_shot_name": current["shot_name"],
    }
    pair["issues"].append(issue)
    if severity == "error":
        pair["valid"] = False


def _compare_pair(
    previous: dict,
    current: dict,
    previous_scene: Optional[dict],
    current_scene: Optional[dict],
    assets_by_id: dict[str, dict],
    cards_by_asset: dict[str, dict],
    cards_by_name: dict[str, dict],
) -> dict:
    pair = {
        "previous": _endpoint(previous, previous_scene),
        "current": _endpoint(current, current_scene),
        "same_scene": previous.get("scene_id") == current.get("scene_id") and previous.get("scene_id") is not None,
        "valid": True,
        "review_required": False,
        "issues": [],
    }
    same_scene = pair["same_scene"]
    previous_characters = _asset_index(previous, assets_by_id)
    current_characters = _asset_index(current, assets_by_id)
    added = sorted(set(current_characters) - set(previous_characters))
    removed = sorted(set(previous_characters) - set(current_characters))
    previous_wardrobes = _wardrobes(previous, assets_by_id, cards_by_asset, cards_by_name)
    current_wardrobes = _wardrobes(current, assets_by_id, cards_by_asset, cards_by_name)
    wardrobe_changes = []
    for key in sorted(set(previous_wardrobes) & set(current_wardrobes)):
        before, after = previous_wardrobes[key]["value"], current_wardrobes[key]["value"]
        if before and after and before != after:
            wardrobe_changes.append({
                "character_id": current_wardrobes[key]["id"],
                "character_name": current_wardrobes[key]["name"],
                "previous": before,
                "current": after,
            })

    previous_location = _location(previous, previous_scene, assets_by_id)
    current_location = _location(current, current_scene, assets_by_id)
    previous_lighting = _lighting(previous, previous_scene)
    current_lighting = _lighting(current, current_scene)
    previous_gaze = _gaze(previous)
    current_gaze = _gaze(current)
    previous_motion = _motion(previous)
    current_motion = _motion(current)
    previous_aspect = _aspect_ratio(previous)
    current_aspect = _aspect_ratio(current)
    pair["comparison"] = {
        "characters": {
            "previous": sorted(item["name"] for item in previous_characters.values()),
            "current": sorted(item["name"] for item in current_characters.values()),
            "added": [current_characters[key]["name"] for key in added],
            "removed": [previous_characters[key]["name"] for key in removed],
        },
        "wardrobe": {
            "previous": {item["name"]: item["value"] for item in previous_wardrobes.values() if item["value"]},
            "current": {item["name"]: item["value"] for item in current_wardrobes.values() if item["value"]},
            "changed": wardrobe_changes,
        },
        "location": {"previous": previous_location, "current": current_location},
        "lighting": {"previous": previous_lighting, "current": current_lighting},
        "gaze": {"previous": previous_gaze, "current": current_gaze},
        "motion": {"previous": previous_motion, "current": current_motion},
        "framing": {
            "previous_aspect_ratio": previous_aspect,
            "current_aspect_ratio": current_aspect,
            "previous_shot_type": _text(previous.get("shot_type")),
            "current_shot_type": _text(current.get("shot_type")),
        },
    }

    if not same_scene:
        pair["boundary_note"] = "场景边界：角色、服装、地点和灯光变化按场景切换处理，未作为连续性错误。"
        return pair

    if added or removed:
        _add_issue(
            pair,
            code="characters_changed",
            category="characters",
            message=f"相邻镜头角色绑定发生变化：新增 {len(added)} 个、移除 {len(removed)} 个。",
            suggestions=["确认角色进出画面是否为剧本意图；若需保持连续，请在当前镜头绑定与上一镜头相同的角色卡。"],
            fields=["assets", "scene_asset_ids", "shot_asset_ids"],
        )

    if wardrobe_changes:
        names = "、".join(item["character_name"] for item in wardrobe_changes)
        _add_issue(
            pair,
            code="wardrobe_changed",
            category="wardrobe",
            message=f"角色 {names} 的显式服装状态在相邻镜头间发生变化。",
            suggestions=["确认换装是否有剧情依据；若无，请统一两个镜头的 wardrobe_state 或复用同一版角色设定图。"],
            fields=["generation_recipe.params.wardrobe_state", "assets", "world_cards"],
        )

    if previous_location and current_location and previous_location != current_location:
        _add_issue(
            pair,
            code="location_changed",
            category="location",
            message=f"同一场景的地点元数据从“{previous_location}”变为“{current_location}”。",
            suggestions=["统一场景地点字段或确认这是有意的场景转换；如需连续，请复用同一地点卡和场景配方。"],
            fields=["scene_id", "screenplay_location", "generation_recipe.params.location"],
        )

    lighting_fields = [key for key in previous_lighting if previous_lighting[key] and current_lighting[key] and previous_lighting[key] != current_lighting[key]]
    if lighting_fields:
        _add_issue(
            pair,
            code="lighting_changed",
            category="lighting",
            message=f"同一场景的灯光/时间元数据发生变化：{', '.join(lighting_fields)}。",
            suggestions=["确认光线变化是否有镜头内理由；否则统一 time_of_day、mood 和 lighting，并复用相同风格参考。"],
            fields=[f"scene.{field}" for field in lighting_fields],
        )

    previous_direction = previous_gaze.get("direction")
    current_direction = current_gaze.get("direction")
    if previous_direction and current_direction and previous_direction != current_direction:
        _add_issue(
            pair,
            code="gaze_direction_changed",
            category="gaze",
            message=f"显式视线方向从“{previous_direction}”变为“{current_direction}”。",
            suggestions=["确认反打是否跨越动作轴；必要时加入中性过渡镜头，或统一两个镜头的 eyeline/look_direction。"],
            fields=["generation_recipe.params.gaze_direction", "generation_recipe.params.eyeline"],
        )
    previous_angle, current_angle = previous_gaze.get("horizontal_angle"), current_gaze.get("horizontal_angle")
    if previous_angle is not None and current_angle is not None:
        delta = abs((current_angle - previous_angle + 180) % 360 - 180)
        if delta > 135:
            _add_issue(
                pair,
                code="gaze_axis_jump",
                category="gaze",
                message=f"相邻镜头水平机位变化约 {delta:.0f}°，可能造成视线/动作轴跳跃。",
                suggestions=["检查 horizontal_angle 或相机 rotation_y；保持动作轴同侧，或插入一个中性角度镜头。"],
                fields=["generation_recipe.params.horizontal_angle", "camera_params.rotation_y"],
            )

    opposite_motion = {
        "pan_left": "pan_right", "pan_right": "pan_left",
        "truck_left": "truck_right", "truck_right": "truck_left",
        "orbit_left": "orbit_right", "orbit_right": "orbit_left",
        "arc_left": "arc_right", "arc_right": "arc_left",
        "dolly_in": "dolly_out", "dolly_out": "dolly_in",
        "zoom_in": "zoom_out", "zoom_out": "zoom_in",
        "tilt_up": "tilt_down", "tilt_down": "tilt_up",
        "crane_up": "crane_down", "crane_down": "crane_up",
        "pedestal_up": "pedestal_down", "pedestal_down": "pedestal_up",
    }
    if previous_motion and current_motion and opposite_motion.get(previous_motion) == current_motion:
        _add_issue(
            pair,
            code="motion_direction_reversed",
            category="motion",
            message=f"相邻镜头运镜方向从“{previous_motion}”反转为“{current_motion}”。",
            suggestions=["确认反向运动是否为剪辑意图；否则保持同向运镜，或增加 static/neutral 过渡镜头。"],
            fields=["camera_movement.preset", "generation_recipe.params.camera_movement"],
        )

    if previous_aspect is not None and current_aspect is not None and abs(previous_aspect - current_aspect) > 0.01:
        _add_issue(
            pair,
            code="framing_aspect_changed",
            category="framing",
            message=f"相邻镜头画幅比例从 {previous_aspect:.3f} 变为 {current_aspect:.3f}。",
            suggestions=["统一 width/height 或 aspect_ratio；如果需要切换横竖屏，请在场景或交付预设中显式标记。"],
            fields=["generation_recipe.params.width", "generation_recipe.params.height", "generation_recipe.params.aspect_ratio"],
        )

    pair["review_required"] = bool(pair["issues"])
    return pair


@router.post("/{project_id}/analyze")
async def analyze_shot_continuity(project_id: str, request: ShotContinuityRequest):
    project_dir = _project_dir(project_id)
    shots = _load_list(project_dir / "shots.json", "shots")
    scenes = _load_list(project_dir / "scenes.json", "scenes")
    assets = _load_list(project_dir / "assets.json", "assets")
    cards = _load_world_cards()
    scenes_by_id = {str(scene.get("id")): scene for scene in scenes if scene.get("id")}
    assets_by_id = {str(asset.get("id")): asset for asset in assets if asset.get("id")}
    cards_by_asset = {
        str(card.get("linked_asset_id")): card
        for card in cards
        if card.get("linked_asset_id") and card.get("kind") == "character"
    }
    cards_by_name = {
        str(card.get("name")).strip().lower(): card
        for card in cards
        if card.get("name") and card.get("kind") == "character"
    }

    visible_shots = [shot for shot in shots if request.include_hidden or not shot.get("hidden")]
    ordered = _ordered_shots(visible_shots, scenes_by_id)
    if request.shot_ids is not None:
        by_id = {str(shot.get("id")): shot for shot in ordered if shot.get("id")}
        missing = [shot_id for shot_id in request.shot_ids if shot_id not in by_id]
        if missing:
            raise HTTPException(status_code=404, detail={"message": "Shot not found", "shot_ids": missing})
        selected = {shot_id for shot_id in request.shot_ids}
        ordered = [shot for shot in ordered if str(shot.get("id")) in selected]

    pairs = [
        _compare_pair(
            previous,
            current,
            scenes_by_id.get(str(previous.get("scene_id"))),
            scenes_by_id.get(str(current.get("scene_id"))),
            assets_by_id,
            cards_by_asset,
            cards_by_name,
        )
        for previous, current in zip(ordered, ordered[1:])
    ]
    issues = [issue for pair in pairs for issue in pair["issues"]]
    errors = [issue for issue in issues if issue["severity"] == "error"]
    warnings = [issue for issue in issues if issue["severity"] == "warning"]
    return {
        "project_id": project_id,
        "checked_count": len(ordered),
        "pair_count": len(pairs),
        "valid": not errors,
        "review_required": bool(issues),
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "pairs_with_issues": sum(bool(pair["issues"]) for pair in pairs),
        },
        "pairs": pairs,
        "issues": issues,
    }
