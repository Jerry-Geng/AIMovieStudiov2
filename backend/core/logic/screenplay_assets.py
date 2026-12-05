"""Resolve storyboard reference selections against the project asset library."""

from dataclasses import dataclass

from core.logic.scene_recipe import sync_scene_recipe_into_shot


def _asset_name(value: str) -> str:
    return " ".join(value.split()).lower()


def _location_name(scene: dict) -> str:
    location = (scene.get("screenplay_location") or "").strip()
    if location:
        return location
    heading = (scene.get("name") or "").strip()
    for prefix in ("INT./EXT.", "EXT./INT.", "INT/EXT.", "EXT/INT.", "INT.", "EXT.", "INT ", "EXT "):
        if heading.upper().startswith(prefix):
            heading = heading[len(prefix):].strip()
            break
    return heading.split(" - ", 1)[0].strip()


@dataclass(frozen=True)
class ScreenplayAssetIndex:
    by_id: dict[str, dict]
    by_name: dict[tuple[str, str], list[dict]]


def index_screenplay_assets(project_assets: list[dict]) -> ScreenplayAssetIndex:
    assets_by_id = {asset["id"]: asset for asset in project_assets if asset.get("id")}
    by_name: dict[tuple[str, str], list[dict]] = {}
    for asset in assets_by_id.values():
        name = _asset_name(asset.get("name") or "")
        if name and asset.get("primary_image"):
            by_name.setdefault((asset.get("type") or "", name), []).append(asset)
    return ScreenplayAssetIndex(assets_by_id, by_name)


def build_screenplay_assets(
    item: dict, scene: dict, project_assets: list[dict] | ScreenplayAssetIndex,
) -> list[dict]:
    index = index_screenplay_assets(project_assets) if isinstance(project_assets, list) else project_assets
    assets_by_id = index.by_id

    def uniquely_named(kind: str, name: str):
        matches = index.by_name.get((kind, _asset_name(name)), [])
        return matches[0] if len(matches) == 1 else None

    selected: dict[str, dict] = {}

    def add(asset, kind: str):
        if not asset or asset.get("type") != kind or asset["id"] in selected:
            return
        selected[asset["id"]] = {
            "asset_id": asset["id"],
            "asset_type": kind,
            "asset_name": asset.get("name") or "",
            "image_path": asset.get("primary_image"),
            "retention": "fully_preserved",
        }

    default_location = (scene.get("defaults") or {}).get("location_id")
    if default_location:
        add(assets_by_id.get(default_location), "location")
    elif not any(ref.get("asset_type") == "location" for ref in scene.get("reference_assets") or []):
        add(uniquely_named("location", _location_name(scene)), "location")

    characters = item.get("character_asset_ids")
    if isinstance(characters, list):
        for asset_id in characters:
            if isinstance(asset_id, str):
                add(assets_by_id.get(asset_id), "character")
    else:
        for line in item.get("dialogue_blocks") or []:
            add(uniquely_named("character", line.get("character") or ""), "character")

    props = item.get("prop_asset_ids")
    if isinstance(props, list):
        for asset_id in props:
            if isinstance(asset_id, str):
                add(assets_by_id.get(asset_id), "prop")
    return list(selected.values())


def can_sync_screenplay_assets(shot: dict) -> bool:
    return (
        not shot.get("hidden")
        and shot.get("status") in (None, "draft", "planned")
        and not any(shot.get(field) for field in (
            "frame_image_path", "angle_images", "video_clip_path", "video_takes", "audio_clip_path",
        ))
    )


def sync_screenplay_assets(
    shot: dict, item: dict, scene: dict, project_assets: list[dict], recipe_assets: list[dict],
) -> None:
    sync_scene_recipe_into_shot(
        shot, recipe_assets, screenplay_assets=build_screenplay_assets(item, scene, project_assets),
    )
