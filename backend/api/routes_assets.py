"""
Asset Routes - CRUD for characters, locations, props, vehicles.

All assets are stored in the Vault as JSON + media files.
"""

import json
import os
import uuid
import shutil
import asyncio
import tempfile
from io import BytesIO
from pathlib import Path
from typing import List, Optional
from datetime import datetime
from urllib.parse import unquote

import httpx
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import JSONResponse, FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from core.schemas.asset import (
    Asset, AssetType, AssetStatus, AssetCreateRequest,
    AssetGenerateRequest, AssetResponse,
)
from core.logic.asset_primary_versions import primary_image_versions, project_primary_image_path
from core.logic.asset_usage import build_asset_usage

router = APIRouter()

VAULT_DIR = Path(__file__).parent.parent / "assets"
_PRIMARY_IMAGE_EXTENSIONS = {
    "PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp", "TIFF": ".tiff",
}
_MAX_PRIMARY_IMAGE_BYTES = 64 * 1024 * 1024


def _project_dir(project_id: str) -> Path:
    d = VAULT_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _assets_index(project_id: str) -> Path:
    return _project_dir(project_id) / "assets.json"


def _load_assets(project_id: str) -> List[dict]:
    idx = _assets_index(project_id)
    if idx.exists():
        with open(idx, "r") as f:
            return json.load(f)
    return []


def _save_assets(project_id: str, assets: List[dict]):
    idx = _assets_index(project_id).resolve()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=idx.parent, delete=False) as f:
            temporary = Path(f.name)
            json.dump(assets, f, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        if idx.exists():
            shutil.copymode(idx, temporary)
        else:
            temporary.chmod(0o644)
        temporary.replace(idx)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _find_asset(project_id: str, asset_id: str) -> Optional[dict]:
    for a in _load_assets(project_id):
        if a["id"] == asset_id:
            return a
    return None


def _asset_to_response(a: dict) -> dict:
    versions = primary_image_versions(a)
    return {
        "id": a["id"],
        "project_id": a["project_id"],
        "type": a["type"],
        "name": a["name"],
        "version": a.get("version", 1),
        "status": a.get("status", "draft"),
        "primary_image": a.get("primary_image"),
        "primary_image_versions": versions,
        "active_primary_version": next(
            (item["version"] for item in versions if item["image_url"] == a.get("primary_image")), None,
        ),
        "character_sheet_path": a.get("character_sheet_path"),
        "use_character_sheet_for_generation": a.get("use_character_sheet_for_generation", False),
        "thumbnail": a.get("thumbnail"),
        "folder_path": a.get("folder_path"),
        "tags": a.get("tags", []),
        "description": a.get("description"),
        "generation_prompt": a.get("generation_prompt"),
        "character_data": a.get("character_data"),
        "location_data": a.get("location_data"),
        "created_at": a.get("created_at"),
        "updated_at": a.get("updated_at"),
    }


def _version_asset_folder(project_id: str, asset_id: str) -> Path:
    for part in (project_id, asset_id):
        if not part or part in {".", ".."} or "/" in part or "\\" in part or "\0" in part:
            raise HTTPException(status_code=400, detail="Invalid asset location")
    vault = VAULT_DIR.resolve()
    project = (vault / project_id).resolve()
    folder = (project / asset_id).resolve()
    if project != vault / project_id or folder != project / asset_id:
        raise HTTPException(status_code=400, detail="Invalid asset location")
    return folder


def _verified_image_extension(data: bytes) -> str:
    if len(data) > _MAX_PRIMARY_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Primary reference image exceeds 64 MiB")
    try:
        with Image.open(BytesIO(data)) as image:
            extension = _PRIMARY_IMAGE_EXTENSIONS.get(image.format)
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise HTTPException(status_code=422, detail="Invalid primary reference image") from e
    if not extension:
        raise HTTPException(status_code=422, detail="Unsupported primary reference image format")
    return extension


def _activate_primary_version(asset: dict, version: dict) -> None:
    image_url = version["image_url"]
    asset.update(
        primary_image=image_url,
        thumbnail=image_url,
        generation_prompt=version.get("generation_prompt"),
        status=AssetStatus.READY.value,
        updated_at=datetime.utcnow().isoformat(),
    )


def _publish_primary_version(
    project_id: str, asset: dict, assets: list[dict], image_data: bytes, extension: str,
    generation_prompt: Optional[str] = None,
) -> dict:
    versions = primary_image_versions(asset)
    version_number = max((item["version"] for item in versions), default=0) + 1
    folder = _version_asset_folder(project_id, asset["id"])
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"primary-v{version_number}-{uuid.uuid4().hex}{extension}"
    path = folder / filename
    version = {
        "version": version_number,
        "image_url": f"/assets/{project_id}/{asset['id']}/{filename}",
        "created_at": datetime.utcnow().isoformat(),
        "generation_prompt": generation_prompt,
    }
    # Reserve a new file, then publish its pointer and history together.
    output = path.open("xb")
    try:
        with output:
            output.write(image_data)
            output.flush()
            os.fsync(output.fileno())
        asset["primary_image_versions"] = [*versions, version]
        asset["folder_path"] = str(folder)
        _activate_primary_version(asset, version)
        _save_assets(project_id, assets)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return _asset_to_response(asset)


# =============================================================================
# Video Upload Endpoints (MUST be before parameterized routes to avoid conflicts)
# =============================================================================

async def _stream_upload_to_file(file: UploadFile, dest: Path, chunk_size: int = 1024 * 1024) -> int:
    """Stream an uploaded file to disk in chunks without buffering it all in memory.

    Returns the total number of bytes written.
    """
    total = 0
    with open(dest, "wb") as out:
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            await asyncio.to_thread(out.write, chunk)
            total += len(chunk)
    return total


def _ffprobe_duration(path: Path) -> Optional[float]:
    """Return a media file's duration in seconds via ffprobe, or None."""
    import subprocess
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            d = float(result.stdout.strip())
            if d > 0:
                return d
    except Exception:
        pass
    return None


def _list_videos_sync(videos_dir: Path, project_id: str, allowed_extensions: set) -> list:
    """Build the video listing (stat + ffprobe per file). Runs in a worker thread."""
    videos = []
    for p in sorted(videos_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in allowed_extensions:
            stat = p.stat()
            videos.append({
                "filename": p.name,
                "video_url": f"/assets/{project_id}/videos/{p.name}",
                "size_bytes": stat.st_size,
                "modified_at": datetime.utcfromtimestamp(stat.st_mtime).isoformat(),
                "duration_seconds": _ffprobe_duration(p),
            })
    return videos


@router.post("/videos/upload")
async def upload_video(
    file: UploadFile = File(..., description="Video file to upload"),
    project_id: str = Form(default="default", description="Project ID"),
):
    allowed_extensions = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
    ext = Path(file.filename).suffix.lower() if file.filename else ""

    if ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type. Allowed: {', '.join(allowed_extensions)}"
        )

    videos_dir = VAULT_DIR / project_id / "videos"
    videos_dir.mkdir(parents=True, exist_ok=True)

    file_path = videos_dir / file.filename

    counter = 1
    original_stem = file_path.stem
    while file_path.exists():
        file_path = videos_dir / f"{original_stem}_{counter}{ext}"
        counter += 1

    size_bytes = await _stream_upload_to_file(file, file_path)

    # Extract duration using ffprobe (in a worker thread — it blocks)
    duration_seconds = await asyncio.to_thread(_ffprobe_duration, file_path)

    return {
        "filename": file_path.name,
        "path": str(file_path),
        "size_bytes": size_bytes,
        "video_url": f"/assets/{project_id}/videos/{file_path.name}",
        "duration_seconds": duration_seconds,
    }


@router.get("/videos/list")
async def list_videos(project_id: str = Query(default="default")):
    videos_dir = VAULT_DIR / project_id / "videos"
    videos_dir.mkdir(parents=True, exist_ok=True)

    allowed_extensions = {".mp4", ".mov", ".avi", ".mkv", ".webm"}

    # stat + ffprobe per file blocks; run the whole listing off the event loop
    videos = await asyncio.to_thread(_list_videos_sync, videos_dir, project_id, allowed_extensions)

    return {"project_id": project_id, "videos": videos}


@router.delete("/videos/{project_id}/{filename:path}")
async def delete_video(project_id: str, filename: str):
    decoded_filename = unquote(filename)
    videos_dir = VAULT_DIR / project_id / "videos"
    file_path = videos_dir / decoded_filename

    if not file_path.exists():
        if videos_dir.exists():
            for f in videos_dir.iterdir():
                if f.name.lower() == decoded_filename.lower():
                    file_path = f
                    break

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Video not found: {decoded_filename}")

    file_path.unlink()
    return {"deleted": True, "filename": file_path.name}


# =============================================================================
# Image Upload Endpoints (for timeline library — plates, graphics, hold frames)
# =============================================================================

@router.post("/images/upload")
async def upload_image(
    file: UploadFile = File(..., description="Image file to upload"),
    project_id: str = Form(default="default", description="Project ID"),
):
    allowed_extensions = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".gif"}
    ext = Path(file.filename).suffix.lower() if file.filename else ""

    if ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type. Allowed: {', '.join(allowed_extensions)}"
        )

    images_dir = VAULT_DIR / project_id / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    file_path = images_dir / file.filename

    counter = 1
    original_stem = file_path.stem
    while file_path.exists():
        file_path = images_dir / f"{original_stem}_{counter}{ext}"
        counter += 1

    size_bytes = await _stream_upload_to_file(file, file_path)

    return {
        "filename": file_path.name,
        "image_url": f"/assets/{project_id}/images/{file_path.name}",
        "size_bytes": size_bytes,
    }


@router.get("/images/list")
async def list_images(project_id: str = Query(default="default")):
    images_dir = VAULT_DIR / project_id / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    allowed_extensions = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".gif"}
    images = []

    for p in sorted(images_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in allowed_extensions:
            images.append({
                "filename": p.name,
                "image_url": f"/assets/{project_id}/images/{p.name}",
                "size_bytes": p.stat().st_size,
                "modified_at": datetime.utcfromtimestamp(p.stat().st_mtime).isoformat(),
            })

    return {"project_id": project_id, "images": images}


@router.post("/images/save-from-url")
async def save_image_from_url(project_id: str, image_url: str, filename: Optional[str] = None):
    """Download a generated image from a remote URL and save it to the vault's images/ directory.

    Used to persist generated storyboard frames so they appear in the Library.
    """
    images_dir = VAULT_DIR / project_id / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    # Determine filename
    if not filename:
        # Try to extract from URL, or generate one
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(image_url)
        url_filename = Path(parsed.path).name
        if url_filename and "." in url_filename:
            filename = url_filename
        else:
            import uuid as _uuid
            filename = f"generated_{_uuid.uuid4().hex[:8]}.png"

    # Avoid collisions
    dest = images_dir / filename
    if dest.exists():
        stem = dest.stem
        suffix = dest.suffix
        counter = 1
        while dest.exists():
            dest = images_dir / f"{stem}_{counter}{suffix}"
            counter += 1
        filename = dest.name

    try:
        # Handle local /assets/ paths (ComfyUI output already in vault)
        if image_url.startswith("/assets/"):
            src = VAULT_DIR / image_url[len("/assets/"):]
            if src.exists():
                await asyncio.to_thread(shutil.copy2, str(src), str(dest))
            else:
                raise HTTPException(status_code=400, detail=f"Local image not found: {src}")
        else:
            # Download from remote URL (Fal, Replicate, ComfyUI view URL)
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.get(image_url)
                resp.raise_for_status()
                await asyncio.to_thread(dest.write_bytes, resp.content)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Failed to download image: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save image: {e}")

    return {
        "filename": filename,
        "image_url": f"/assets/{project_id}/images/{filename}",
        "size_bytes": dest.stat().st_size,
    }


@router.delete("/images/{project_id}/{filename:path}")
async def delete_image(project_id: str, filename: str):
    decoded_filename = unquote(filename)
    images_dir = VAULT_DIR / project_id / "images"
    file_path = images_dir / decoded_filename

    if not file_path.exists():
        if images_dir.exists():
            for f in images_dir.iterdir():
                if f.name.lower() == decoded_filename.lower():
                    file_path = f
                    break

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Image not found: {decoded_filename}")

    file_path.unlink()
    return {"deleted": True, "filename": file_path.name}


@router.get("/{project_id}")
async def list_assets(project_id: str, asset_type: Optional[str] = None):
    assets = _load_assets(project_id)
    if asset_type:
        assets = [a for a in assets if a["type"] == asset_type]
    return [_asset_to_response(a) for a in assets]


# Registered at both "" and "/" so FastAPI never issues its slash-redirect.
# That redirect returns an absolute Location built from the host the backend
# was called on (http://localhost:8001/...). The browser is told to follow it
# directly, bypassing the Next.js proxy, which only resolves when the browser
# happens to be on the same machine as the backend.
@router.post("", include_in_schema=False)
@router.post("/")
async def create_asset(req: AssetCreateRequest):
    asset_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    asset = {
        "id": asset_id,
        "project_id": req.project_id,
        "type": req.type.value,
        "name": req.name,
        "version": 1,
        "status": AssetStatus.DRAFT.value,
        "primary_image": None,
        "thumbnail": None,
        "folder_path": None,
        "tags": req.tags,
        "description": req.description,
        "character_data": None,
        "location_data": None,
        "created_at": now,
        "updated_at": now,
    }
    assets = _load_assets(req.project_id)
    assets.append(asset)
    _save_assets(req.project_id, assets)
    return _asset_to_response(asset)


@router.get("/{project_id}/{asset_id}")
async def get_asset(project_id: str, asset_id: str):
    a = _find_asset(project_id, asset_id)
    if not a:
        raise HTTPException(status_code=404, detail="Asset not found")
    return _asset_to_response(a)


@router.get("/{project_id}/{asset_id}/usage")
async def get_asset_usage(project_id: str, asset_id: str):
    folder = _version_asset_folder(project_id, asset_id)

    def read_usage():
        def read_index(name: str) -> list[dict]:
            try:
                with (folder.parent / name).open(encoding="utf-8") as source:
                    records = json.load(source)
            except FileNotFoundError:
                return []
            return [item for item in records if item.get("project_id", project_id) == project_id]

        project_assets = read_index("assets.json")
        asset = next((item for item in project_assets if item["id"] == asset_id), None)
        if not asset:
            raise HTTPException(status_code=404, detail="Asset not found")
        return build_asset_usage(asset, project_assets, read_index("scenes.json"), read_index("shots.json"))

    return await asyncio.to_thread(read_usage)


@router.put("/{project_id}/{asset_id}")
async def update_asset(project_id: str, asset_id: str, updates: dict):
    assets = _load_assets(project_id)
    for a in assets:
        if a["id"] == asset_id:
            managed = {"primary_image", "primary_image_versions", "active_primary_version"}
            if managed.intersection(updates):
                current = _asset_to_response(a)
                if any(updates[key] != current[key] for key in managed.intersection(updates)):
                    raise HTTPException(status_code=422, detail="Use the primary image version endpoints")
            updates = {key: value for key, value in updates.items() if key not in managed}
            a.update(updates)
            a["updated_at"] = datetime.utcnow().isoformat()
            _save_assets(project_id, assets)
            return _asset_to_response(a)
    raise HTTPException(status_code=404, detail="Asset not found")


@router.post("/{project_id}/{asset_id}/primary-image/versions")
async def upload_primary_image_version(project_id: str, asset_id: str, file: UploadFile = File(...)):
    _version_asset_folder(project_id, asset_id)
    if not _find_asset(project_id, asset_id):
        raise HTTPException(status_code=404, detail="Asset not found")
    data = await file.read(_MAX_PRIMARY_IMAGE_BYTES + 1)
    extension = await asyncio.to_thread(_verified_image_extension, data)
    assets = _load_assets(project_id)
    asset = next((item for item in assets if item["id"] == asset_id), None)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    return _publish_primary_version(project_id, asset, assets, data, extension)


@router.post("/{project_id}/{asset_id}/primary-image/versions/{version_number}/activate")
async def activate_primary_image_version(project_id: str, asset_id: str, version_number: int):
    _version_asset_folder(project_id, asset_id)
    assets = _load_assets(project_id)
    asset = next((item for item in assets if item["id"] == asset_id), None)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    versions = primary_image_versions(asset)
    version = next((item for item in versions if item["version"] == version_number), None)
    if not version:
        raise HTTPException(status_code=404, detail="Primary image version not found")
    if project_primary_image_path(VAULT_DIR, project_id, version["image_url"]) is None:
        raise HTTPException(status_code=404, detail="Primary image file is missing from the project")
    if asset.get("primary_image") != version["image_url"]:
        asset["primary_image_versions"] = versions
        _activate_primary_version(asset, version)
        _save_assets(project_id, assets)
    return _asset_to_response(asset)


@router.delete("/{project_id}/{asset_id}")
async def delete_asset(project_id: str, asset_id: str):
    assets = _load_assets(project_id)
    filtered = [a for a in assets if a["id"] != asset_id]
    if len(filtered) == len(assets):
        raise HTTPException(status_code=404, detail="Asset not found")
    _save_assets(project_id, filtered)
    return {"status": "deleted", "id": asset_id}


@router.post("/upload")
async def upload_asset(
    project_id: str = Form(...),
    name: str = Form(...),
    asset_type: str = Form(...),
    description: str = Form(None),
    file: UploadFile = File(...),
):
    asset_id = str(uuid.uuid4())
    asset_folder = _project_dir(project_id) / asset_id
    asset_folder.mkdir(parents=True, exist_ok=True)

    ext = Path(file.filename).suffix or ".png"
    filename = f"primary{ext}"
    filepath = asset_folder / filename
    with open(filepath, "wb") as f:
        shutil.copyfileobj(file.file, f)

    image_url = f"/assets/{project_id}/{asset_id}/{filename}"
    now = datetime.utcnow().isoformat()
    asset = {
        "id": asset_id,
        "project_id": project_id,
        "type": asset_type,
        "name": name,
        "version": 1,
        "status": AssetStatus.READY.value,
        "primary_image": image_url,
        "thumbnail": image_url,
        "folder_path": str(asset_folder),
        "tags": [],
        "description": description,
        "character_data": None,
        "location_data": None,
        "created_at": now,
        "updated_at": now,
    }
    assets = _load_assets(project_id)
    assets.append(asset)
    _save_assets(project_id, assets)

    # Auto-analyze uploaded asset with VLM for rich description
    asyncio.create_task(_auto_analyze_asset(project_id, asset_id, image_url))

    return _asset_to_response(asset)


class SaveGeneratedRequest(BaseModel):
    project_id: str
    image_url: str
    asset_type: str = "character"
    name: str
    description: Optional[str] = None
    prompt: Optional[str] = None
    asset_id: Optional[str] = None  # If provided, update existing asset


@router.post("/save-generated")
async def save_generated_image(req: SaveGeneratedRequest):
    """Save a generated image as a new primary image version."""
    asset_id = req.asset_id or str(uuid.uuid4())
    _version_asset_folder(req.project_id, asset_id)
    if req.asset_id and not _find_asset(req.project_id, asset_id):
        raise HTTPException(status_code=404, detail="Asset not found")

    if req.image_url.startswith("/assets/"):
        local_path = (VAULT_DIR / unquote(req.image_url.split("?", 1)[0][len("/assets/"):])).resolve()
        if not local_path.is_relative_to(VAULT_DIR.resolve()) or not local_path.is_file():
            raise HTTPException(status_code=404, detail="Image not found in Vault")

        def read_image():
            with local_path.open("rb") as source:
                return source.read(_MAX_PRIMARY_IMAGE_BYTES + 1)

        image_data = await asyncio.to_thread(read_image)
    else:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream("GET", req.image_url) as response:
                    if response.status_code != 200:
                        raise HTTPException(
                            status_code=502, detail=f"Failed to download image: HTTP {response.status_code}",
                        )
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > _MAX_PRIMARY_IMAGE_BYTES:
                            raise HTTPException(status_code=413, detail="Primary reference image exceeds 64 MiB")
                        data.extend(chunk)
                    image_data = bytes(data)
        except httpx.RequestError as e:
            raise HTTPException(status_code=502, detail="Failed to download image") from e

    extension = await asyncio.to_thread(_verified_image_extension, image_data)
    # Reload after all I/O that yields, so another asset edit is not overwritten.
    assets = _load_assets(req.project_id)
    if req.asset_id:
        asset = next((item for item in assets if item["id"] == asset_id), None)
        if not asset:
            raise HTTPException(status_code=404, detail="Asset not found")
        if req.prompt and not asset.get("description"):
            asset["description"] = req.prompt
    else:
        asset = {
            "id": asset_id,
            "project_id": req.project_id,
            "type": req.asset_type,
            "name": req.name,
            "version": 1,
            "tags": [],
            "description": req.description or req.prompt,
            "character_data": None,
            "location_data": None,
            "created_at": datetime.utcnow().isoformat(),
        }
        assets.append(asset)

    result = _publish_primary_version(req.project_id, asset, assets, image_data, extension, req.prompt)
    asyncio.create_task(_auto_analyze_asset(req.project_id, asset_id, result["primary_image"]))
    return result


async def _auto_analyze_asset(project_id: str, asset_id: str, image_path: str):
    """Background task: analyze asset image with Qwen2.5-VL and update description.

    Submits a VLM captioning job to ComfyUI, polls for completion, then
    updates the asset's description with the generated text. This ensures
    all assets have rich descriptions for storyboard prompt enrichment.
    """
    try:
        from core.drivers import get_image_driver
        driver = get_image_driver("qwen_image_edit")
        if not driver:
            print(f"[auto-analyze] no driver available, skipping asset {asset_id}")
            return

        print(f"[auto-analyze] starting VLM analysis for asset {asset_id}")
        response = await driver.analyze_character(image_path)
        if response.status != "processing" and response.status != "pending":
            print(f"[auto-analyze] analysis submission failed: {response.error_message}")
            return

        job_id = response.job_id
        # Poll for completion (max 120 seconds)
        for _ in range(60):
            await asyncio.sleep(2)
            status_resp = await driver.check_analysis_status(job_id)
            if status_resp.status == "completed":
                desc = (status_resp.metadata or {}).get("description", "")
                if desc:
                    assets = _load_assets(project_id)
                    for a in assets:
                        if a["id"] == asset_id:
                            if a.get("primary_image") != image_path:
                                return
                            a["description"] = desc
                            a["updated_at"] = datetime.utcnow().isoformat()
                            _save_assets(project_id, assets)
                            print(f"[auto-analyze] updated asset {asset_id} description")
                            break
                else:
                    print(f"[auto-analyze] completed but no description returned for {asset_id}")
                return
            elif status_resp.status == "failed":
                print(f"[auto-analyze] analysis failed for {asset_id}: {status_resp.error_message}")
                return
        print(f"[auto-analyze] timed out for asset {asset_id}")
    except Exception as e:
        print(f"[auto-analyze] error for asset {asset_id}: {e}")


# =============================================================================
# Waveform & Thumbnail Generation (ffmpeg)
# =============================================================================

@router.get("/waveform/{project_id}/{filename:path}")
async def get_waveform(project_id: str, filename: str):
    """Generate waveform peaks from an audio/video file using ffmpeg."""
    # ffmpeg + sample parsing blocks; run off the event loop
    return await asyncio.to_thread(_waveform_sync, project_id, filename)


def _waveform_sync(project_id: str, filename: str) -> dict:
    """Blocking waveform generation. Runs in a worker thread."""
    import subprocess
    import struct

    decoded = unquote(filename)
    # Try to find the file in various locations
    candidates = [
        VAULT_DIR / project_id / "audio" / decoded,
        VAULT_DIR / project_id / "videos" / decoded,
        VAULT_DIR / project_id / decoded,
    ]
    # Also search recursively in audio/ subdirectories (audio/<uuid>/<filename>)
    audio_base = VAULT_DIR / project_id / "audio"
    if audio_base.exists():
        for sub in audio_base.iterdir():
            if sub.is_dir():
                candidates.insert(0, sub / decoded)
            elif sub.name == decoded:
                candidates.insert(0, sub)
    file_path = None
    for c in candidates:
        if c.exists():
            file_path = c
            break
    if not file_path:
        return {"peaks": [], "duration_seconds": 0}

    # Use ffmpeg to extract raw PCM audio data, downsample to get peaks
    # Output: raw s16le mono at low sample rate
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-i", str(file_path),
                "-ac", "1",  # mono
                "-ar", "8000",  # 8kHz sample rate
                "-f", "s16le",  # raw 16-bit signed little-endian
                "-t", "300",  # cap at 5 minutes
                "pipe:1",
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            return {"peaks": [], "duration_seconds": 0}

        if not result.stdout:
            return {"peaks": [], "duration_seconds": 0}

        # Parse raw s16le samples and compute peaks
        samples = result.stdout
        num_samples = len(samples) // 2
        if num_samples == 0:
            return {"peaks": [], "duration_seconds": 0}

        # Group samples into ~200 buckets for waveform display
        bucket_size = max(1, num_samples // 200)
        peaks = []
        for i in range(0, num_samples, bucket_size):
            chunk = samples[i * 2:(i + bucket_size) * 2]
            if len(chunk) < 2:
                break
            vals = [struct.unpack_from("<h", chunk, j)[0] for j in range(0, len(chunk) - 1, 2)]
            if vals:
                peak = max(abs(v) for v in vals) / 32768.0
                peaks.append(round(peak, 4))

        duration = num_samples / 8000.0
        return {"peaks": peaks, "duration_seconds": round(duration, 2)}

    except subprocess.TimeoutExpired:
        return {"peaks": [], "duration_seconds": 0}
    except Exception:
        return {"peaks": [], "duration_seconds": 0}


@router.get("/thumbnails/{project_id}/{filename:path}")
async def get_video_thumbnails(project_id: str, filename: str, count: int = Query(default=6, ge=1, le=20)):
    """Generate thumbnail strip from a video file using ffmpeg."""
    # ffprobe + ffmpeg per thumbnail blocks; run off the event loop
    return await asyncio.to_thread(_video_thumbnails_sync, project_id, filename, count)


def _video_thumbnails_sync(project_id: str, filename: str, count: int) -> dict:
    """Blocking thumbnail generation. Runs in a worker thread."""
    import subprocess
    import base64

    decoded = unquote(filename)
    candidates = [
        VAULT_DIR / project_id / "videos" / decoded,
        VAULT_DIR / project_id / decoded,
    ]
    file_path = None
    for c in candidates:
        if c.exists():
            file_path = c
            break
    if not file_path:
        return {"thumbnails": [], "duration_seconds": 0}

    try:
        # Get video duration first
        duration_result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(file_path)],
            capture_output=True, text=True, timeout=10,
        )
        if duration_result.returncode != 0:
            return {"thumbnails": [], "duration_seconds": 0}
        duration = float(duration_result.stdout.strip())

        if duration <= 0:
            return {"thumbnails": [], "duration_seconds": 0}

        # Generate thumbnails at evenly spaced timestamps
        thumbnails = []
        for i in range(count):
            t = (duration / (count + 1)) * (i + 1)
            result = subprocess.run(
                [
                    "ffmpeg", "-ss", str(t), "-i", str(file_path),
                    "-vframes", "1", "-vf", "scale=80:45",
                    "-f", "image2", "-vcodec", "mjpeg", "pipe:1",
                ],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout:
                b64 = base64.b64encode(result.stdout).decode("ascii")
                thumbnails.append(f"data:image/jpeg;base64,{b64}")

        return {"thumbnails": thumbnails, "duration_seconds": duration}

    except subprocess.TimeoutExpired:
        return {"thumbnails": [], "duration_seconds": 0}
    except Exception:
        return {"thumbnails": [], "duration_seconds": 0}
