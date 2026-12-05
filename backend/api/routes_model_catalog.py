"""Unified model and production capability catalog.

Generation drivers already expose a small amount of metadata for their
dropdowns.  This route turns those declarations into one catalog and adds
the non-generation capabilities that are part of the workstation: the AI
Director text service, Qwen-VL analysis, and the local ffmpeg editing stack.

The service entries are deliberately marked as ``entry_type=service``.  They
are discoverable in the same catalog, but are not presented as executable
image/video/audio drivers.
"""

import os
import shutil
from typing import Iterable, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from core.drivers import list_audio_drivers, list_image_drivers, list_video_drivers
from core.drivers.base import DriverInfo
from core.logic.resource_estimates import (
    EstimateModality,
    ResourceEstimate,
    estimate_resource,
    profile_summary,
)


router = APIRouter()

ModelModality = Literal["image", "video", "audio", "text", "analysis", "editing"]


class CatalogModel(BaseModel):
    """A model or local service with machine-readable capabilities."""

    model_id: str
    display_name: str
    modality: ModelModality
    entry_type: Literal["driver", "service"] = "driver"
    category: str
    description: str = ""
    source_driver: Optional[str] = None
    supported_features: List[str] = Field(default_factory=list)
    available: bool = True
    availability_reason: Optional[str] = None
    requires_api_key: bool = False
    api_key_env_var: Optional[str] = None
    max_width: Optional[int] = None
    max_height: Optional[int] = None
    max_duration_seconds: Optional[float] = None
    max_reference_images: int = 0
    max_reference_videos: int = 0
    max_reference_audio: int = 0
    max_total_references: int = 0
    resolution_tiers: List[str] = Field(default_factory=list)
    supports_loras: bool = False
    supports_audio_input: bool = False
    estimated_vram_gb: Optional[float] = None
    concurrency_limit: int = 1
    compute_unit: str = "seconds"
    estimate_basis: str = ""
    cost_estimate_available: bool = False
    cost_currency: Optional[str] = None
    cost_basis: str = ""


class ModelCatalogResponse(BaseModel):
    version: int = 1
    models: List[CatalogModel] = Field(default_factory=list)


def _api_key_is_available(info: DriverInfo) -> bool:
    if not info.requires_api_key:
        return True
    return bool(info.api_key_env_var and os.getenv(info.api_key_env_var, "").strip())


def _catalog_from_driver(modality: Literal["image", "video", "audio"], info: DriverInfo) -> CatalogModel:
    """Normalize DriverInfo without changing the existing generation API."""

    available = _api_key_is_available(info)
    reason = None if available else f"requires {info.api_key_env_var or 'provider credentials'}"

    if modality == "image":
        max_images = info.max_reference_images
        max_videos = 0
        max_audio = 0
        max_total = max_images
        max_duration = None
        audio_input = False
    elif modality == "video":
        max_images = info.max_reference_images
        max_videos = info.max_reference_videos
        max_audio = info.max_reference_audio
        max_total = info.max_total_references
        max_duration = info.max_duration_seconds
        audio_input = max_audio > 0 or any(
            feature in info.supported_features
            for feature in ("audio_lock", "image_audio_to_video", "native_audio")
        )
    else:
        max_images = 0
        max_videos = 0
        max_audio = info.max_reference_audio
        max_total = max_audio
        max_duration = None
        audio_input = max_audio > 0 or "audio_input" in info.supported_features

    estimate_fields = profile_summary(info.driver_id, modality, info.category.value)
    return CatalogModel(
        model_id=info.driver_id,
        display_name=info.display_name,
        modality=modality,
        entry_type="driver",
        category=info.category.value,
        description=info.description,
        source_driver=info.driver_id,
        supported_features=list(info.supported_features),
        available=available,
        availability_reason=reason,
        requires_api_key=info.requires_api_key,
        api_key_env_var=info.api_key_env_var,
        max_width=info.max_width if modality in ("image", "video") else None,
        max_height=info.max_height if modality in ("image", "video") else None,
        max_duration_seconds=max_duration,
        max_reference_images=max_images,
        max_reference_videos=max_videos,
        max_reference_audio=max_audio,
        max_total_references=max_total,
        resolution_tiers=list(info.resolution_tiers),
        supports_loras=info.supports_loras,
        supports_audio_input=audio_input,
        **estimate_fields,
    )


def _has_ffmpeg() -> bool:
    if shutil.which("ffmpeg"):
        return True
    try:
        import imageio_ffmpeg  # type: ignore
        return bool(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        return False


def build_model_catalog() -> List[CatalogModel]:
    """Build a fresh catalog so API-key and custom-workflow changes are visible."""

    models: List[CatalogModel] = []
    models.extend(_catalog_from_driver("image", info) for info in list_image_drivers())
    models.extend(_catalog_from_driver("video", info) for info in list_video_drivers())
    models.extend(_catalog_from_driver("audio", info) for info in list_audio_drivers())

    director_configured = bool(
        os.getenv("OPENAI_API_KEY", "").strip()
        or os.getenv("DIRECTOR_OPENAI_URL", "").strip()
    )
    models.append(CatalogModel(
        model_id="director-text",
        display_name="AI Director (OpenAI-compatible)",
        modality="text",
        entry_type="service",
        category="service",
        description="Script planning, screenplay breakdown, prompt compilation, and structured director patches.",
        source_driver="director",
        supported_features=["script_planning", "screenplay_breakdown", "prompt_compilation", "structured_patch"],
        available=director_configured,
        availability_reason=None if director_configured else "configure OPENAI_API_KEY or DIRECTOR_OPENAI_URL",
    ))

    analysis_registered = any(info.driver_id == "qwen_image_edit" for info in list_image_drivers())
    models.append(CatalogModel(
        model_id="qwen-vl-analysis",
        display_name="Qwen2.5-VL Asset Analysis",
        modality="analysis",
        entry_type="service",
        category="local",
        description="Character and asset captioning through the ComfyUI-QwenVL custom node.",
        source_driver="qwen_image_edit",
        supported_features=["image_analysis", "asset_captioning", "character_description"],
        available=analysis_registered,
        availability_reason=(
            "requires the ComfyUI-QwenVL custom node; checked when submitted"
            if analysis_registered else "image analysis driver is not registered"
        ),
        max_reference_images=1,
        max_total_references=1,
    ))

    editing_available = _has_ffmpeg()
    models.append(CatalogModel(
        model_id="ffmpeg-timeline",
        display_name="ffmpeg Timeline / Export",
        modality="editing",
        entry_type="service",
        category="local",
        description="Local timeline rendering, preview conversion, audio processing, MP4, EDL, and XML export.",
        source_driver="ffmpeg",
        supported_features=["timeline_render", "preview_render", "mp4_export", "edl_export", "xml_export"],
        available=editing_available,
        availability_reason=None if editing_available else "install ffmpeg or imageio_ffmpeg",
        resolution_tiers=["480p", "720p", "1080p"],
    ))

    return sorted(models, key=lambda item: (item.modality, item.display_name.lower(), item.model_id))


def filter_catalog(
    models: Iterable[CatalogModel],
    *,
    modality: Optional[ModelModality] = None,
    min_reference_images: int = 0,
    min_reference_videos: int = 0,
    min_reference_audio: int = 0,
    min_width: Optional[int] = None,
    min_height: Optional[int] = None,
    min_duration_seconds: Optional[float] = None,
    requires_audio_input: bool = False,
    requires_loras: bool = False,
) -> List[CatalogModel]:
    """Apply capability requirements used by the UI and batch preflight."""

    filtered: List[CatalogModel] = []
    for model in models:
        if modality and model.modality != modality:
            continue
        if model.max_reference_images < min_reference_images:
            continue
        if model.max_reference_videos < min_reference_videos:
            continue
        if model.max_reference_audio < min_reference_audio:
            continue
        if min_width is not None and (model.max_width is None or model.max_width < min_width):
            continue
        if min_height is not None and (model.max_height is None or model.max_height < min_height):
            continue
        if min_duration_seconds is not None and (
            model.max_duration_seconds is None or model.max_duration_seconds < min_duration_seconds
        ):
            continue
        if requires_audio_input and not model.supports_audio_input:
            continue
        if requires_loras and not model.supports_loras:
            continue
        filtered.append(model)
    return filtered


class ModelEstimateRequest(BaseModel):
    model_id: str
    modality: EstimateModality
    count: int = Field(default=1, ge=1, le=5000)
    width: Optional[int] = Field(default=None, ge=1, le=16384)
    height: Optional[int] = Field(default=None, ge=1, le=16384)
    duration_seconds: Optional[float] = Field(default=None, ge=0, le=3600)
    resolution_tier: Optional[str] = None
    reference_count: int = Field(default=0, ge=0, le=64)
    steps: Optional[int] = Field(default=None, ge=1, le=200)


@router.post("/estimate", response_model=ResourceEstimate)
async def estimate_model_resources(req: ModelEstimateRequest) -> ResourceEstimate:
    """Estimate resource usage for a concrete generation request.

    The endpoint intentionally returns a planning estimate and its basis. It
    never claims provider pricing when no deployment-specific price table is
    configured.
    """

    model = next(
        (
            item for item in build_model_catalog()
            if item.model_id == req.model_id and item.modality == req.modality
        ),
        None,
    )
    if model is None:
        raise HTTPException(status_code=404, detail=f"Unknown model or modality: {req.model_id}/{req.modality}")
    if model.entry_type != "driver":
        raise HTTPException(status_code=422, detail="Resource estimates are only available for generation drivers")

    return estimate_resource(
        model_id=model.model_id,
        display_name=model.display_name,
        modality=req.modality,
        category=model.category,
        count=req.count,
        width=req.width,
        height=req.height,
        duration_seconds=req.duration_seconds,
        resolution_tier=req.resolution_tier,
        reference_count=req.reference_count,
        steps=req.steps,
        max_width=model.max_width,
        max_height=model.max_height,
        max_duration_seconds=model.max_duration_seconds,
        resolution_tiers=model.resolution_tiers,
    )


@router.get("", response_model=ModelCatalogResponse)
async def get_model_catalog(
    modality: Optional[ModelModality] = Query(default=None),
    min_reference_images: int = Query(default=0, ge=0),
    min_reference_videos: int = Query(default=0, ge=0),
    min_reference_audio: int = Query(default=0, ge=0),
    min_width: Optional[int] = Query(default=None, ge=1),
    min_height: Optional[int] = Query(default=None, ge=1),
    min_duration_seconds: Optional[float] = Query(default=None, ge=0),
    requires_audio_input: bool = Query(default=False),
    requires_loras: bool = Query(default=False),
) -> ModelCatalogResponse:
    models = filter_catalog(
        build_model_catalog(),
        modality=modality,
        min_reference_images=min_reference_images,
        min_reference_videos=min_reference_videos,
        min_reference_audio=min_reference_audio,
        min_width=min_width,
        min_height=min_height,
        min_duration_seconds=min_duration_seconds,
        requires_audio_input=requires_audio_input,
        requires_loras=requires_loras,
    )
    return ModelCatalogResponse(models=models)
