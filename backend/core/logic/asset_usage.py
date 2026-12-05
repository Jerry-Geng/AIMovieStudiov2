"""Project-local usage of an asset card, independent of generation history."""

from core.logic.asset_primary_versions import primary_image_versions
from core.logic.screenplay_assets import build_screenplay_assets, index_screenplay_assets
from core.logic.shot_asset_references import shot_asset_reference_image


def build_asset_usage(asset: dict, project_assets: list[dict], scenes: list[dict], shots: list[dict]) -> dict:
    asset_id = asset["id"]
    kind = asset.get("type")
    ordered_scenes = sorted(scenes, key=lambda scene: scene.get("sequence_order") or 0)
    scene_order = {scene["id"]: position for position, scene in enumerate(ordered_scenes)}
    scenes_by_id = {scene["id"]: scene for scene in ordered_scenes}
    screenplay_index = index_screenplay_assets(project_assets)
    current_image = asset.get("primary_image")
    current_version = next(
        (item["version"] for item in primary_image_versions(asset) if item["image_url"] == current_image), None,
    )

    scene_usage = []
    plan_usage = []
    for scene in ordered_scenes:
        scene_id = scene["id"]
        name = scene.get("name") or ""
        sources = []
        if any((scene.get("defaults") or {}).get(key) == asset_id for key in ("hero_cast_id", "location_id", "prop_id")):
            sources.append("scene_default")
        if any(ref.get("asset_id") == asset_id for ref in scene.get("reference_assets") or []):
            sources.append("scene_reference")

        plan = scene.get("script_breakdown") or []
        if kind == "location" and plan and not sources:
            # A heading match is shared by all plan entries of this scene.
            if any(ref["asset_id"] == asset_id for ref in build_screenplay_assets({}, scene, screenplay_index)):
                sources.append("heading_match")
        if sources:
            scene_usage.append({"scene_id": scene_id, "name": name, "sources": sources})

        if kind not in {"character", "prop"}:
            continue
        for position, item in enumerate(plan):
            if not any(ref["asset_id"] == asset_id for ref in build_screenplay_assets(item, scene, screenplay_index)):
                continue
            selections = item.get("character_asset_ids" if kind == "character" else "prop_asset_ids")
            plan_usage.append({
                "scene_id": scene_id,
                "scene_name": name,
                "plan_index": position,
                "name": item.get("name") or "",
                "sources": ["plan_selection" if isinstance(selections, list) else "dialogue_match"],
            })

    shot_usage = []
    for shot in sorted(shots, key=lambda item: (
        scene_order.get(item.get("scene_id"), len(scene_order)), item.get("sequence_order") or 0,
    )):
        binding = next(
            (item for item in (shot.get("assets") or []) if isinstance(item, dict) and item.get("asset_id") == asset_id),
            None,
        )
        if not binding:
            continue
        sources = []
        if asset_id in (shot.get("scene_asset_ids") or []):
            sources.append("scene_inherited")
        if (
            asset_id not in (shot.get("excluded_screenplay_asset_ids") or [])
            and any(item.get("asset_id") == asset_id and item.get("image_path") for item in shot.get("screenplay_assets") or [])
        ):
            sources.append("plan_synced")
        if asset_id in (shot.get("shot_asset_ids") or []):
            sources.append("shot_manual")

        reference = shot_asset_reference_image(binding, asset)
        pin = binding.get("primary_image_pin") or {}
        reference_version = None
        if pin:
            reference_kind = "pinned"
            reference_version = pin["version"]
        elif not reference:
            reference_kind = "missing"
        elif kind == "character" and asset.get("use_character_sheet_for_generation") and reference == asset.get("character_sheet_path"):
            reference_kind = "sheet"
        elif reference == current_image:
            reference_kind = "current"
            reference_version = current_version
        else:
            reference_kind = "snapshot"

        scene = scenes_by_id.get(shot.get("scene_id"))
        shot_usage.append({
            "shot_id": shot["id"],
            "scene_id": scene["id"] if scene else None,
            "scene_name": scene.get("name") if scene else None,
            "name": shot.get("name") or "",
            "sources": sources or ["existing_binding"],
            "reference_kind": reference_kind,
            "reference_version": reference_version,
            "hidden": bool(shot.get("hidden")),
        })

    return {"scenes": scene_usage, "plans": plan_usage, "shots": shot_usage}
