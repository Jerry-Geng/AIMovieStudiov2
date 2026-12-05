"""Resolve the effective image of a shot's asset binding."""


def shot_asset_reference_image(binding: dict, asset: dict | None) -> str | None:
    pin = binding.get("primary_image_pin")
    if pin:
        return pin.get("image_url")

    asset = asset or {}
    if asset.get("type") == "character" and asset.get("use_character_sheet_for_generation"):
        if asset.get("character_sheet_path"):
            return asset["character_sheet_path"]
    return asset.get("primary_image") or binding.get("image_path")
