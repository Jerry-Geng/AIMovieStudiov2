"""Deterministic resource estimates shared by the model catalog and jobs.

These are planning estimates, not promises about provider latency.  The
profile is intentionally centralized so a deployment can calibrate it from
completed jobs without changing every generation route or frontend panel.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from math import ceil
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


EstimateModality = Literal["image", "video", "audio"]


class ResourceEstimate(BaseModel):
    model_id: str
    display_name: str
    modality: EstimateModality
    count: int = 1
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None
    resolution_tier: Optional[str] = None
    reference_count: int = 0
    concurrency_limit: int = 1
    estimated_wall_seconds: float = 0.0
    estimated_compute_seconds: float = 0.0
    estimated_vram_gb: Optional[float] = None
    compute_unit: str = "seconds"
    estimated_cost: Optional[float] = None
    cost_currency: Optional[str] = None
    cost_basis: str = ""
    estimate_basis: str = "heuristic"
    warnings: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class EstimateProfile:
    estimated_vram_gb: Optional[float]
    base_seconds: float
    per_megapixel_seconds: float = 0.0
    per_duration_second_seconds: float = 0.0
    per_reference_seconds: float = 0.0
    max_concurrency: int = 1
    cost_per_request: Optional[float] = None
    cost_per_duration_second: Optional[float] = None
    cost_currency: Optional[str] = None
    cost_basis: str = ""
    compute_unit: str = "gpu_seconds"
    estimate_basis: str = "heuristic default"


_LOCAL_DEFAULTS = {
    "image": EstimateProfile(
        estimated_vram_gb=20.0,
        base_seconds=18.0,
        per_megapixel_seconds=5.0,
        per_reference_seconds=2.0,
        cost_basis="local inference; electricity is not priced",
    ),
    "video": EstimateProfile(
        estimated_vram_gb=24.0,
        base_seconds=28.0,
        per_duration_second_seconds=8.0,
        per_reference_seconds=3.0,
        cost_basis="local inference; electricity is not priced",
    ),
    "audio": EstimateProfile(
        estimated_vram_gb=8.0,
        base_seconds=8.0,
        per_duration_second_seconds=1.5,
        cost_basis="local inference; electricity is not priced",
    ),
}

_CLOUD_DEFAULTS = {
    "image": EstimateProfile(
        estimated_vram_gb=None,
        base_seconds=20.0,
        per_megapixel_seconds=3.0,
        per_reference_seconds=1.0,
        max_concurrency=4,
        cost_basis="provider pricing not configured",
        compute_unit="provider_seconds",
    ),
    "video": EstimateProfile(
        estimated_vram_gb=None,
        base_seconds=30.0,
        per_duration_second_seconds=5.0,
        per_reference_seconds=1.5,
        max_concurrency=4,
        cost_basis="provider pricing not configured",
        compute_unit="provider_seconds",
    ),
    "audio": EstimateProfile(
        estimated_vram_gb=None,
        base_seconds=8.0,
        per_duration_second_seconds=1.0,
        max_concurrency=4,
        cost_basis="provider pricing not configured",
        compute_unit="provider_seconds",
    ),
}

_MODEL_OVERRIDES: dict[str, EstimateProfile] = {
    "qwen_image": replace(_LOCAL_DEFAULTS["image"], estimated_vram_gb=20.0, estimate_basis="Qwen Image V100 heuristic"),
    "qwen_image_edit": replace(_LOCAL_DEFAULTS["image"], estimated_vram_gb=22.0, base_seconds=24.0, estimate_basis="Qwen Image Edit V100 heuristic"),
    "qwen_multiangle": replace(_LOCAL_DEFAULTS["image"], estimated_vram_gb=24.0, base_seconds=32.0, estimate_basis="Qwen Multiangle V100 heuristic"),
    "flux2": replace(_LOCAL_DEFAULTS["image"], estimated_vram_gb=24.0, base_seconds=38.0, estimate_basis="Flux 2 V100 heuristic"),
    "flux2_kontext": replace(_LOCAL_DEFAULTS["image"], estimated_vram_gb=24.0, base_seconds=38.0, estimate_basis="Flux Kontext V100 heuristic"),
    "ltx_video_2_3": replace(_LOCAL_DEFAULTS["video"], estimated_vram_gb=28.0, base_seconds=34.0, estimate_basis="LTX Video 2.3 V100 heuristic"),
    "wan_video": replace(_LOCAL_DEFAULTS["video"], estimated_vram_gb=28.0, base_seconds=38.0, estimate_basis="Wan Video V100 heuristic"),
    "minimax_h3": replace(_LOCAL_DEFAULTS["video"], estimated_vram_gb=30.0, base_seconds=48.0, estimate_basis="MiniMax H3 V100 heuristic"),
}


def profile_for(model_id: str, modality: EstimateModality, category: str) -> EstimateProfile:
    if model_id in _MODEL_OVERRIDES:
        return _MODEL_OVERRIDES[model_id]
    if category == "cloud":
        return _CLOUD_DEFAULTS[modality]
    return _LOCAL_DEFAULTS[modality]


def profile_summary(model_id: str, modality: EstimateModality, category: str) -> dict:
    profile = profile_for(model_id, modality, category)
    return {
        "estimated_vram_gb": profile.estimated_vram_gb,
        "concurrency_limit": profile.max_concurrency,
        "estimate_basis": profile.estimate_basis,
        "compute_unit": profile.compute_unit,
        "cost_currency": profile.cost_currency,
        "cost_estimate_available": profile.cost_per_request is not None or profile.cost_per_duration_second is not None,
        "cost_basis": profile.cost_basis,
    }


def driver_estimate_options(info: Any, fallback_model_id: str) -> dict[str, Any]:
    """Read optional capability fields without coupling routes to test doubles.

    Real drivers expose ``DriverInfo``. A few route-level tests intentionally
    use a minimal namespace, so planning metadata must not make generation
    require presentation-only fields such as ``display_name``.
    """
    category = getattr(info, "category", "local")
    category = getattr(category, "value", category) or "local"
    return {
        "display_name": getattr(info, "display_name", fallback_model_id),
        "category": str(category),
        "max_width": getattr(info, "max_width", None),
        "max_height": getattr(info, "max_height", None),
        "max_duration_seconds": getattr(info, "max_duration_seconds", None),
        "resolution_tiers": getattr(info, "resolution_tiers", None),
    }


def estimate_resource(
    *,
    model_id: str,
    display_name: str,
    modality: EstimateModality,
    category: str,
    count: int = 1,
    width: Optional[int] = None,
    height: Optional[int] = None,
    duration_seconds: Optional[float] = None,
    resolution_tier: Optional[str] = None,
    reference_count: int = 0,
    steps: Optional[int] = None,
    max_width: Optional[int] = None,
    max_height: Optional[int] = None,
    max_duration_seconds: Optional[float] = None,
    resolution_tiers: Optional[list[str]] = None,
) -> ResourceEstimate:
    profile = profile_for(model_id, modality, category)
    count = max(1, int(count))
    reference_count = max(0, int(reference_count))
    duration = max(0.0, float(duration_seconds or 0.0))
    megapixels = ((width or 0) * (height or 0)) / 1_000_000
    if modality == "audio" and duration <= 0:
        duration = 1.0

    resolution_factor = 0.55 if resolution_tier == "fast" else 1.0
    step_factor = 1.0
    if steps is not None:
        step_factor = max(0.5, min(2.0, float(steps) / 25.0))
    per_item = profile.base_seconds
    per_item += profile.per_megapixel_seconds * max(megapixels, 0.0)
    per_item += profile.per_duration_second_seconds * duration
    per_item += profile.per_reference_seconds * reference_count
    per_item *= resolution_factor * step_factor
    per_item = max(0.1, per_item)
    waves = ceil(count / profile.max_concurrency)

    warnings: list[str] = []
    if max_width and width and width > max_width:
        warnings.append(f"width exceeds model limit ({max_width}px)")
    if max_height and height and height > max_height:
        warnings.append(f"height exceeds model limit ({max_height}px)")
    if max_duration_seconds and duration_seconds and duration_seconds > max_duration_seconds:
        warnings.append(f"duration exceeds model limit ({max_duration_seconds:g}s)")
    if resolution_tier and resolution_tiers and resolution_tier not in resolution_tiers:
        warnings.append(f"resolution tier '{resolution_tier}' is not declared by the model")
    if waves > 1:
        warnings.append(f"batch will run in {waves} concurrency waves")

    cost = None
    if profile.cost_per_request is not None or profile.cost_per_duration_second is not None:
        cost = (profile.cost_per_request or 0.0) * count
        cost += (profile.cost_per_duration_second or 0.0) * duration * count

    return ResourceEstimate(
        model_id=model_id,
        display_name=display_name,
        modality=modality,
        count=count,
        width=width,
        height=height,
        duration_seconds=duration_seconds,
        resolution_tier=resolution_tier,
        reference_count=reference_count,
        concurrency_limit=profile.max_concurrency,
        estimated_wall_seconds=round(per_item * waves, 2),
        estimated_compute_seconds=round(per_item * count, 2),
        estimated_vram_gb=profile.estimated_vram_gb,
        compute_unit=profile.compute_unit,
        estimated_cost=round(cost, 4) if cost is not None else None,
        cost_currency=profile.cost_currency,
        cost_basis=profile.cost_basis,
        estimate_basis=profile.estimate_basis,
        warnings=warnings,
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def attach_estimate_metadata(
    metadata: dict | None,
    estimate: ResourceEstimate,
    *,
    submitted_at: str,
    status: str,
    observed_at: Optional[str] = None,
    output_count: Optional[int] = None,
) -> dict:
    """Add a stable estimate and actual observation to a driver response."""

    observed = observed_at or now_iso()
    actual: dict = {"status": status, "observed_at": observed}
    try:
        started = datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))
        ended = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        actual["elapsed_seconds"] = round(max(0.0, (ended - started).total_seconds()), 3)
    except (TypeError, ValueError):
        pass
    if output_count is not None:
        actual["output_count"] = output_count
    result = dict(metadata or {})
    result["resource_estimate"] = {
        **estimate.model_dump(),
        "submitted_at": submitted_at,
    }
    result["resource_actual"] = actual
    return result
