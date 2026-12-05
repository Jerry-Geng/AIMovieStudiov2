"""Read primary image history and resolve immutable project-local image paths."""

from pathlib import Path
from urllib.parse import unquote


def primary_image_versions(asset: dict) -> list[dict]:
    versions = list(asset.get("primary_image_versions") or [])
    current = asset.get("primary_image")
    # Existing assets keep their original URL and become the first known version.
    if current and not any(item["image_url"] == current for item in versions):
        versions.append({
            "version": max((item["version"] for item in versions), default=0) + 1,
            "image_url": current,
            "created_at": asset.get("updated_at") or asset.get("created_at"),
            "generation_prompt": asset.get("generation_prompt"),
        })
    return versions


def project_primary_image_path(vault: Path, project_id: str, image_url: str) -> Path | None:
    prefix = f"/assets/{project_id}/"
    if not image_url.startswith(prefix) or project_id in {"", ".", ".."} or "/" in project_id or "\\" in project_id:
        return None
    assets = vault.resolve()
    project = assets / project_id
    try:
        if project.resolve() != project:
            return None
        path = (project / unquote(image_url[len(prefix):])).resolve()
        return path if path.is_relative_to(project) and path.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None
