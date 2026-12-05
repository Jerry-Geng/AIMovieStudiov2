"""Unified, credential-safe configuration and health status for drivers."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import List, Literal, Optional

import aiohttp
from fastapi import APIRouter
from pydantic import BaseModel, Field

from api.routes_settings import WORKFLOWS_DIR, _load_settings, get_custom_workflows
from core.drivers import list_audio_drivers, list_image_drivers, list_video_drivers
from core.security import mask_secret, public_endpoint


router = APIRouter()


class DriverConfigStatus(BaseModel):
    driver_id: str
    display_name: str
    kind: Literal["comfyui", "cloud", "workflow", "service"]
    category: str
    status: str
    endpoint: Optional[str] = None
    credential_ref: Optional[str] = None
    credential_configured: bool = False
    credential_masked: Optional[str] = None
    model_ids: List[str] = Field(default_factory=list)
    detail: str = ""


class DriverConfigResponse(BaseModel):
    version: int = 1
    generated_at: str
    drivers: List[DriverConfigStatus] = Field(default_factory=list)


async def _probe_comfy(url: str, auth_token: str) -> tuple[str, str]:
    headers = {"Authorization": f"Bearer {auth_token}"} if auth_token else {}
    try:
        timeout = aiohttp.ClientTimeout(total=1.5)
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(f"{url.rstrip('/')}/system_stats", timeout=timeout) as response:
                if response.status in (401, 403):
                    return "unauthorized", "ComfyUI rejected the configured credentials"
                if response.status >= 500:
                    return "error", f"ComfyUI returned HTTP {response.status}"
                if response.status >= 400:
                    return "error", f"ComfyUI returned HTTP {response.status}"
                return "healthy", "ComfyUI responded to system_stats"
    except (aiohttp.ClientError, TimeoutError, OSError) as exc:
        return "unreachable", f"ComfyUI health check failed: {type(exc).__name__}"


def _credential_status(env_name: str, *, configured_override: bool | None = None) -> tuple[bool, str, str | None]:
    configured = bool(os.getenv(env_name, "").strip()) if configured_override is None else configured_override
    return configured, f"env:{env_name}", mask_secret(os.getenv(env_name, "")) if configured and env_name != "COMFY_AUTH_TOKEN" else None


def _model_ids_for_env(env_name: str) -> list[str]:
    drivers = list_image_drivers() + list_video_drivers() + list_audio_drivers()
    return sorted({driver.driver_id for driver in drivers if driver.api_key_env_var == env_name})


async def build_driver_config() -> DriverConfigResponse:
    settings = _load_settings()
    comfy = settings.get("comfy_config", {}) if isinstance(settings, dict) else {}
    comfy_url = comfy.get("url") or os.getenv("COMFY_URL", "http://127.0.0.1:8188")
    comfy_token = comfy.get("auth_token") or os.getenv("COMFY_AUTH_TOKEN", "")
    comfy_status, comfy_detail = await _probe_comfy(comfy_url, comfy_token)
    image_ids = [driver.driver_id for driver in list_image_drivers()]
    video_ids = [driver.driver_id for driver in list_video_drivers()]
    audio_ids = [driver.driver_id for driver in list_audio_drivers()]

    entries = [DriverConfigStatus(
        driver_id="comfyui",
        display_name="ComfyUI",
        kind="comfyui",
        category="local",
        status=comfy_status,
        endpoint=public_endpoint(comfy_url),
        credential_ref="server-side:COMFY_AUTH_TOKEN",
        credential_configured=bool(comfy_token),
        credential_masked=None,
        model_ids=sorted(set(image_ids + video_ids + audio_ids)),
        detail=comfy_detail,
    )]

    provider_specs = [
        ("fal", "Fal.ai", "FAL_KEY"),
        ("replicate", "Replicate", "REPLICATE_API_TOKEN"),
    ]
    for driver_id, display_name, env_name in provider_specs:
        configured, credential_ref, masked = _credential_status(env_name)
        entries.append(DriverConfigStatus(
            driver_id=driver_id,
            display_name=display_name,
            kind="cloud",
            category="cloud",
            status="configured" if configured else "missing_credentials",
            credential_ref=credential_ref,
            credential_configured=configured,
            credential_masked=masked,
            model_ids=_model_ids_for_env(env_name),
            detail="Credential is available to the server-side driver" if configured else f"Set {env_name} in Settings",
        ))

    director_url = os.getenv("DIRECTOR_OPENAI_URL", "")
    director_key = os.getenv("OPENAI_API_KEY", "")
    director_configured = bool(director_url.strip() or director_key.strip())
    entries.append(DriverConfigStatus(
        driver_id="director",
        display_name="AI Director",
        kind="service",
        category="service",
        status="configured" if director_configured else "missing_credentials",
        endpoint=public_endpoint(director_url) if director_url else None,
        credential_ref="env:OPENAI_API_KEY",
        credential_configured=director_configured,
        credential_masked=mask_secret(director_key),
        model_ids=["director-text"],
        detail="OpenAI-compatible endpoint configured" if director_configured else "Configure OPENAI_API_KEY or DIRECTOR_OPENAI_URL",
    ))

    for workflow in get_custom_workflows():
        workflow_file = workflow.get("workflow_file") or f"{workflow.get('driver_id', '')}.json"
        exists = bool(workflow_file) and (WORKFLOWS_DIR / workflow_file).is_file()
        entries.append(DriverConfigStatus(
            driver_id=str(workflow.get("driver_id", "custom-workflow")),
            display_name=str(workflow.get("display_name", workflow.get("driver_id", "Custom workflow"))),
            kind="workflow",
            category="local",
            status="ready" if exists else "missing_workflow",
            endpoint=public_endpoint(comfy_url),
            credential_ref="server-side:COMFY_AUTH_TOKEN",
            credential_configured=bool(comfy_token),
            credential_masked=None,
            model_ids=[str(workflow.get("driver_id", ""))] if workflow.get("driver_id") else [],
            detail="Workflow file is registered" if exists else f"Workflow file not found: {workflow_file}",
        ))

    return DriverConfigResponse(
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        drivers=sorted(entries, key=lambda item: (item.kind, item.display_name.lower(), item.driver_id)),
    )


@router.get("", response_model=DriverConfigResponse)
async def get_driver_config() -> DriverConfigResponse:
    return await build_driver_config()
