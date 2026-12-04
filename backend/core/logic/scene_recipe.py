"""Build and propagate scene-level asset recipes without losing shot overrides."""
from typing import Any, Dict, List


def build_scene_recipe_assets(scene: dict, project_assets: List[dict]) -> List[dict]:
    assets: List[dict] = []
    positions: Dict[str, int] = {}

    def add(asset: dict) -> None:
        asset_id = asset.get("asset_id")
        if not asset_id or asset_id in positions:
            return
        positions[asset_id] = len(assets)
        assets.append(asset)

    for ref in scene.get("reference_assets", []):
        add({
            "asset_id": ref["asset_id"],
            "asset_name": ref.get("asset_name", ""),
            "image_path": ref.get("image_path"),
            "role": ref.get("asset_type", "character"),
            "retention": ref.get("retention", "fully_preserved"),
        })

    asset_map = {asset.get("id"): asset for asset in project_assets if asset.get("id")}
    defaults = scene.get("defaults", {})
    for key, default_value in defaults.items():
        if not default_value or key not in {"hero_cast_id", "location_id", "prop_id"}:
            continue
        asset = asset_map.get(default_value)
        if not asset:
            continue
        role = "character" if "cast" in key else ("location" if "location" in key else "prop")
        add({
            "asset_id": asset["id"],
            "asset_name": asset.get("name", ""),
            "image_path": asset.get("primary_image"),
            "role": role,
        })
    return assets


def sync_scene_recipe_into_shot(shot: dict, recipe_assets: List[dict]) -> dict:
    current_assets = shot.get("assets", [])
    if not isinstance(current_assets, list):
        current_assets = []
    current_ids = [item.get("asset_id") for item in current_assets if isinstance(item, dict) and item.get("asset_id")]
    recipe_ids = list(dict.fromkeys(item["asset_id"] for item in recipe_assets if item.get("asset_id")))

    if "scene_asset_ids" in shot:
        previous_scene_ids = set(shot.get("scene_asset_ids") or [])
    else:
        # Legacy shots have no provenance. Treat references matching the current
        # recipe as inherited, and preserve every other binding as shot-specific.
        previous_scene_ids = set(current_ids).intersection(recipe_ids)

    if "shot_asset_ids" in shot:
        previous_override_ids = set(shot.get("shot_asset_ids") or [])
    else:
        previous_override_ids = set(current_ids) - previous_scene_ids

    excluded_ids = set(shot.get("excluded_scene_asset_ids") or [])
    active_exclusions = excluded_ids.intersection(recipe_ids)
    active_recipe = [dict(item) for item in recipe_assets if item.get("asset_id") not in active_exclusions]
    active_recipe_ids = [item["asset_id"] for item in active_recipe if item.get("asset_id")]

    overrides = [
        item for item in current_assets
        if isinstance(item, dict)
        and item.get("asset_id")
        and (item["asset_id"] not in previous_scene_ids or item["asset_id"] in previous_override_ids)
    ]
    merged = [dict(item) for item in active_recipe]
    positions = {item["asset_id"]: index for index, item in enumerate(merged) if item.get("asset_id")}
    for item in overrides:
        asset_id = item["asset_id"]
        if asset_id in positions:
            merged[positions[asset_id]] = dict(item)
        else:
            positions[asset_id] = len(merged)
            merged.append(dict(item))

    shot["assets"] = merged
    shot["scene_asset_ids"] = active_recipe_ids
    shot["shot_asset_ids"] = list(dict.fromkeys(item["asset_id"] for item in overrides))
    shot["excluded_scene_asset_ids"] = [
        asset_id for asset_id in recipe_ids if asset_id in active_exclusions
    ]
    return shot
