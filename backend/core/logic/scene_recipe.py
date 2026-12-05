"""Build and propagate scene-level asset recipes without losing shot overrides."""
from typing import Dict, List, Optional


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


def sync_scene_recipe_into_shot(
    shot: dict, recipe_assets: List[dict], *, screenplay_assets: Optional[List[dict]] = None,
) -> dict:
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

    previous_plan = {
        item["asset_id"]: item for item in (shot.get("screenplay_assets") or []) if item.get("asset_id")
    }
    if "shot_asset_ids" in shot:
        previous_override_ids = set(shot.get("shot_asset_ids") or [])
    else:
        previous_override_ids = set(current_ids) - previous_scene_ids - previous_plan.keys()

    excluded_ids = set(shot.get("excluded_scene_asset_ids") or [])
    active_exclusions = excluded_ids.intersection(recipe_ids)
    active_recipe = [dict(item) for item in recipe_assets if item.get("asset_id") not in active_exclusions]
    active_recipe_ids = [item["asset_id"] for item in active_recipe if item.get("asset_id")]

    plan = previous_plan
    if screenplay_assets is not None:
        # Keep the existing reference image for unchanged selections so a new
        # library default does not silently change an established draft.
        plan = {}
        for item in screenplay_assets:
            asset_id = item["asset_id"]
            previous = previous_plan.get(asset_id)
            plan[asset_id] = previous if previous and previous.get("image_path") else item
    excluded_plan_ids = set(shot.get("excluded_screenplay_asset_ids") or []).intersection(plan)
    active_plan = {
        asset_id: item for asset_id, item in plan.items()
        if asset_id not in excluded_plan_ids and item.get("image_path")
    }

    overrides = [
        item for item in current_assets
        if isinstance(item, dict)
        and item.get("asset_id")
        and (
            item["asset_id"] in previous_override_ids
            or (item["asset_id"] not in previous_scene_ids and item["asset_id"] not in previous_plan)
        )
    ]
    merged = {item["asset_id"]: dict(item) for item in active_recipe}
    for asset_id, plan_ref in active_plan.items():
        inherited = merged.get(asset_id)
        if inherited is None:
            merged[asset_id] = dict(plan_ref)
        elif not inherited.get("image_path"):
            inherited["image_path"] = plan_ref["image_path"]
    for item in overrides:
        asset_id = item["asset_id"]
        merged[asset_id] = dict(item)
        if not item.get("image_path") and asset_id in active_plan:
            merged[asset_id]["image_path"] = active_plan[asset_id]["image_path"]
    for item in current_assets:
        if isinstance(item, dict) and item.get("primary_image_pin") and item.get("asset_id") in merged:
            merged[item["asset_id"]]["primary_image_pin"] = dict(item["primary_image_pin"])

    shot["assets"] = list(merged.values())
    shot["scene_asset_ids"] = active_recipe_ids
    shot["shot_asset_ids"] = list(dict.fromkeys(item["asset_id"] for item in overrides))
    shot["excluded_scene_asset_ids"] = [
        asset_id for asset_id in recipe_ids if asset_id in active_exclusions
    ]
    if screenplay_assets is not None or "screenplay_assets" in shot:
        shot["screenplay_assets"] = list(plan.values())
        shot["excluded_screenplay_asset_ids"] = [asset_id for asset_id in plan if asset_id in excluded_plan_ids]
    return shot
