"""Versioned ComfyUI workflow/template repository routes.

The existing ``/settings/workflows`` endpoints register one mutable workflow as
a generation driver.  This module provides the project-facing repository that
can keep workflow, prompt, node configuration, and generator-group snapshots
without changing the driver registry.  Every import is credential-redacted
and carries a resource validation result so incomplete templates remain
visible instead of failing later during generation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import aiohttp
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from api import routes_projects, routes_settings
from core.security import redact_sensitive


router = APIRouter()

VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
TEMPLATES_DIR = VAULT_DIR / "__workflow_templates__"
TEMPLATE_SCHEMA_VERSION = 1
_TEMPLATE_LOCK = asyncio.Lock()
_TEMPLATE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")
_MODEL_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".pth", ".gguf", ".bin")

TemplateKind = Literal["workflow", "prompt", "node_config", "generator_group"]
SHARE_FORMAT = "ai-movie-studio-workflow-share"
SHARE_SCHEMA_VERSION = 1
APP_VERSION = "2.0.0"
_SHARE_PATH_KEYS = {
    "path", "paths", "file", "file_path", "file_paths", "asset_path", "asset_paths",
    "media_path", "media_paths", "source_path", "source_paths", "output_path", "output_paths",
    "reference_image_paths", "reference_video_paths", "reference_audio_paths", "source_url",
    "input_video_filename", "reference_audio_filename", "image", "video", "audio", "media",
}
_ABSOLUTE_PATH_RE = re.compile(r"(?:file://|(?:[A-Za-z]:[\\/])|/(?:home|mnt|tmp|var|root|assets)(?:[\\/]|$))[^\s\"']*")
_EMBEDDED_BLOB_KEYS = {"base64", "blob", "image_data", "video_data", "audio_data"}
MAX_SHARE_PAYLOAD_BYTES = 8 * 1024 * 1024


class ResourceInventoryInput(BaseModel):
    """Optional offline inventory used by imports and deterministic tests."""

    available_nodes: list[str] = Field(default_factory=list, max_length=20_000)
    available_models: dict[str, list[str]] = Field(default_factory=dict)


class TemplateImportRequest(BaseModel):
    name: str | None = Field(default=None, max_length=256)
    kind: TemplateKind | None = None
    description: str = Field(default="", max_length=2_000)
    payload: Any = None
    template_id: str | None = Field(default=None, max_length=128)
    project_id: str | None = Field(default=None, max_length=128)
    project_ids: list[str] = Field(default_factory=list, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)
    inventory: ResourceInventoryInput | None = None
    # Exported packages are accepted directly, so a user can round-trip a
    # template without manually unpacking the JSON in the frontend.
    template: dict[str, Any] | None = None


class TemplateVersionRequest(BaseModel):
    payload: Any = None
    inventory: ResourceInventoryInput | None = None


class TemplateValidationRequest(BaseModel):
    kind: TemplateKind
    payload: Any = None
    inventory: ResourceInventoryInput | None = None


class TemplateBindingRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
    alias: str = Field(default="", max_length=256)


class SharePreviewRequest(BaseModel):
    package: dict[str, Any]
    inventory: ResourceInventoryInput | None = None


class ShareImportRequest(SharePreviewRequest):
    name: str | None = Field(default=None, max_length=256)
    template_id: str | None = Field(default=None, max_length=128)
    project_id: str | None = Field(default=None, max_length=128)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_template_id(value: str) -> str:
    value = value.strip()
    if not _TEMPLATE_ID_RE.fullmatch(value):
        raise HTTPException(status_code=400, detail="template_id must contain only letters, numbers, underscores, or hyphens")
    return value


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_-").lower()
    return slug[:112] or "template"


def _template_path(template_id: str) -> Path:
    template_id = _safe_template_id(template_id)
    destination = (TEMPLATES_DIR / f"{template_id}.json").resolve()
    if destination.parent != TEMPLATES_DIR.resolve():
        raise HTTPException(status_code=400, detail="Invalid template id")
    return destination


def _load_template(template_id: str) -> dict[str, Any]:
    path = _template_path(template_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Template '{template_id}' not found")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Template repository contains invalid JSON") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != TEMPLATE_SCHEMA_VERSION:
        raise HTTPException(status_code=500, detail="Template repository schema is invalid")
    return raw


def _load_templates() -> list[dict[str, Any]]:
    if not TEMPLATES_DIR.exists():
        return []
    templates: list[dict[str, Any]] = []
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(raw, dict) and raw.get("schema_version") == TEMPLATE_SCHEMA_VERSION:
            templates.append(raw)
    return templates


def _save_template(template: dict[str, Any]) -> None:
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    destination = _template_path(str(template["id"]))
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=TEMPLATES_DIR,
            prefix=f".{template['id']}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(template, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save workflow template") from exc


def _validate_project_id(project_id: str) -> str:
    value = project_id.strip()
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail=f"Invalid project id: {project_id}")
    project_dir = (routes_projects.VAULT_DIR / value).resolve()
    if project_dir.parent != routes_projects.VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Project '{value}' not found")
    return value


def _unwrap_workflow(payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload
    # ComfyUI exports and API clients commonly wrap the actual prompt in one
    # of these keys.  Keep ordinary node dictionaries untouched.
    for key in ("prompt", "workflow", "api_workflow"):
        candidate = payload.get(key)
        if isinstance(candidate, (dict, list)):
            if key == "workflow" and isinstance(candidate, dict) and "nodes" not in candidate and not any(
                isinstance(value, dict) and ("class_type" in value or "type" in value)
                for value in candidate.values()
            ):
                continue
            return candidate
    return payload


def _workflow_nodes(payload: Any) -> list[tuple[str, str, dict[str, Any]]]:
    workflow = _unwrap_workflow(payload)
    nodes: list[tuple[str, str, dict[str, Any]]] = []
    if isinstance(workflow, dict) and isinstance(workflow.get("nodes"), list):
        for index, raw in enumerate(workflow["nodes"]):
            if not isinstance(raw, dict):
                continue
            node_type = str(raw.get("class_type") or raw.get("type") or "").strip()
            if node_type:
                nodes.append((str(raw.get("id", index)), node_type, raw))
        return nodes
    if isinstance(workflow, dict):
        for node_id, raw in workflow.items():
            if not isinstance(raw, dict):
                continue
            node_type = str(raw.get("class_type") or raw.get("type") or "").strip()
            if node_type:
                nodes.append((str(node_id), node_type, raw))
    elif isinstance(workflow, list):
        for index, raw in enumerate(workflow):
            if not isinstance(raw, dict):
                continue
            node_type = str(raw.get("class_type") or raw.get("type") or "").strip()
            if node_type:
                nodes.append((str(raw.get("id", index)), node_type, raw))
    return nodes


def _model_references(payload: Any) -> list[dict[str, str]]:
    references: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    field_map = {
        field: (subdir, label)
        for field, subdir, label in (
            (value[0], value[1], value[2])
            for value in routes_settings.MODEL_NODE_MAP.values()
        )
    }
    for node_id, node_type, node in _workflow_nodes(payload):
        inputs = node.get("inputs", {})
        if not isinstance(inputs, dict):
            inputs = {}
        candidates: list[tuple[str, Any]] = []
        for field, value in inputs.items():
            if field in field_map:
                candidates.append((field, value))
        if not candidates and isinstance(node.get("widgets_values"), list):
            for value in node["widgets_values"]:
                if isinstance(value, str) and value.lower().endswith(_MODEL_EXTENSIONS):
                    if node_type in routes_settings.MODEL_NODE_MAP:
                        field, subdir, _label = routes_settings.MODEL_NODE_MAP[node_type]
                    else:
                        field, subdir = "model_name", "models"
                    candidates.append((field, value))
                    break
        for field, value in candidates:
            if not isinstance(value, str) or not value.strip():
                continue
            subdir, label = field_map.get(field, ("models", "Model"))
            filename = value.strip()
            key = (subdir, filename)
            if key in seen:
                continue
            seen.add(key)
            references.append({
                "node_id": node_id,
                "node_type": node_type,
                "field": field,
                "filename": filename,
                "subdirectory": subdir,
                "label": label,
            })
    return references


def _prompt_variables(payload: Any) -> list[str]:
    if not isinstance(payload, str):
        if isinstance(payload, dict):
            text = payload.get("template") or payload.get("prompt") or ""
        else:
            text = ""
    else:
        text = payload
    return sorted(set(re.findall(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_.-]*)\s*\}\}", text)))


def _generator_ids(payload: Any) -> list[str]:
    values = payload.get("generators") if isinstance(payload, dict) else payload
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for item in values:
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict):
            value = item.get("driver_id") or item.get("model_id") or item.get("id")
            if isinstance(value, str) and value.strip():
                result.append(value.strip())
    return result


def _local_model_inventory(model_refs: list[dict[str, str]]) -> dict[str, set[str]]:
    """Return model names that can be verified without contacting ComfyUI."""
    roots: list[Path] = []
    configured = os.getenv("COMFY_MODELS_DIR", "").strip()
    if configured:
        roots.append(Path(configured))
    for raw in (os.getenv("COMFY_EXTRA_MODEL_DIRS", ""),):
        if raw:
            try:
                values = json.loads(raw)
            except json.JSONDecodeError:
                values = []
            if isinstance(values, list):
                roots.extend(Path(value) for value in values if isinstance(value, str) and value.strip())
    result: dict[str, set[str]] = {}
    for reference in model_refs:
        subdir = reference["subdirectory"]
        filename = reference["filename"]
        found = False
        for root in roots:
            candidates = [root / subdir / filename, root / filename]
            if any(candidate.is_file() for candidate in candidates):
                found = True
                break
        result.setdefault(subdir, set()).add(filename if found else "")
    return result


async def _fetch_comfy_inventory(
    node_types: list[str],
    model_refs: list[dict[str, str]],
) -> dict[str, Any]:
    """Query ComfyUI once for node types and model choices.

    A failed probe is not treated as proof that every resource is missing.  The
    result records ``checked=False`` so the UI can distinguish an incomplete
    template from an unavailable ComfyUI server.
    """
    comfy_url = os.getenv("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
    headers = {}
    auth_token = os.getenv("COMFY_AUTH_TOKEN", "")
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    timeout = aiohttp.ClientTimeout(total=2.5)
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(f"{comfy_url}/object_info", timeout=timeout) as response:
                if response.status != 200:
                    return {"checked": False, "source": "comfyui", "error": f"HTTP {response.status}"}
                data = await response.json()
        if not isinstance(data, dict):
            return {"checked": False, "source": "comfyui", "error": "Invalid object_info response"}
        available_nodes = set(str(key) for key in data)
        available_models: dict[str, set[str]] = {}
        for info in data.values():
            if not isinstance(info, dict):
                continue
            input_groups = info.get("input", {})
            if not isinstance(input_groups, dict):
                continue
            for group in input_groups.values():
                if not isinstance(group, dict):
                    continue
                for field, choices in group.items():
                    if field not in {"ckpt_name", "unet_name", "lora_name", "vae_name", "clip_name", "control_net_name", "model_name", "gligen_name", "hypernetwork_name", "style_model_name"}:
                        continue
                    if isinstance(choices, list):
                        values = choices
                    elif isinstance(choices, dict):
                        values = choices.get("values", [])
                    else:
                        values = []
                    if isinstance(values, list):
                        # ComfyUI serializes a tuple choice spec as
                        # ``[ ["file-a.safetensors"], {metadata} ]``.
                        if values and isinstance(values[0], list):
                            values = values[0]
                        available_models.setdefault(field, set()).update(str(value) for value in values)
        # Add local files too.  This matters for custom model directories where
        # the ComfyUI object_info list may be stale until its cache is refreshed.
        for subdir, values in _local_model_inventory(model_refs).items():
            if values:
                available_models.setdefault(subdir, set()).update(value for value in values if value)
        return {
            "checked": True,
            "nodes_checked": True,
            "models_checked": True,
            "source": "comfyui",
            "available_nodes": sorted(available_nodes),
            "available_models": {key: sorted(values) for key, values in available_models.items()},
        }
    except Exception as exc:
        local_models = _local_model_inventory(model_refs)
        if any(values for values in local_models.values()):
            return {
                "checked": True,
                "nodes_checked": False,
                "models_checked": any(values for values in local_models.values()),
                "source": "local-filesystem",
                "available_nodes": [],
                "available_models": {key: sorted(value for value in values if value) for key, values in local_models.items()},
                "error": str(exc),
            }
    return {
        "checked": False,
        "nodes_checked": False,
        "models_checked": False,
        "source": "unavailable",
        "error": str(exc),
    }


def _inventory_sets(
    inventory: ResourceInventoryInput | None,
    fetched: dict[str, Any],
) -> tuple[set[str], dict[str, set[str]], bool, bool, str, str | None]:
    if inventory is not None:
        return (
            set(inventory.available_nodes),
            {key: set(values) for key, values in inventory.available_models.items()},
            True,
            True,
            "provided",
            None,
        )
    return (
        set(fetched.get("available_nodes", [])),
        {key: set(values) for key, values in fetched.get("available_models", {}).items()},
        bool(fetched.get("nodes_checked", fetched.get("checked"))),
        bool(fetched.get("models_checked", fetched.get("checked"))),
        str(fetched.get("source", "unavailable")),
        fetched.get("error"),
    )


def _known_generator_ids() -> set[str]:
    try:
        from core.drivers import list_audio_drivers, list_image_drivers, list_video_drivers

        return {
            driver.driver_id
            for driver in list_image_drivers() + list_video_drivers() + list_audio_drivers()
        }
    except Exception:
        return set()


async def validate_template_payload(
    kind: TemplateKind,
    payload: Any,
    inventory: ResourceInventoryInput | None = None,
) -> dict[str, Any]:
    """Validate structure and enumerate all unavailable resources."""
    errors: list[str] = []
    warnings: list[str] = []
    missing_models: list[dict[str, str]] = []
    missing_nodes: list[str] = []
    missing_generators: list[str] = []
    node_types: list[str] = []
    model_refs: list[dict[str, str]] = []
    variables: list[str] = []

    if payload is None:
        errors.append("payload is required")
    elif kind == "prompt":
        if not isinstance(payload, (str, dict)):
            errors.append("prompt template payload must be a string or object")
        variables = _prompt_variables(payload)
    elif kind == "generator_group":
        if not isinstance(payload, (dict, list)):
            errors.append("generator group payload must be an object or array")
        generator_ids = _generator_ids(payload)
        if not generator_ids:
            errors.append("generator group must contain a non-empty generators array")
        known = _known_generator_ids()
        if known:
            missing_generators = sorted(set(generator_ids) - known)
    elif kind in ("workflow", "node_config"):
        if not isinstance(payload, (dict, list)):
            errors.append(f"{kind} payload must be an object or array")
        nodes = _workflow_nodes(payload)
        if not nodes:
            errors.append(f"{kind} payload does not contain ComfyUI nodes")
        node_types = sorted(set(node_type for _node_id, node_type, _node in nodes))
        model_refs = _model_references(payload)

    fetched: dict[str, Any] = {"checked": True, "nodes_checked": True, "models_checked": True, "source": "not-needed"}
    if kind in ("workflow", "node_config") and not errors:
        fetched = await _fetch_comfy_inventory(node_types, model_refs) if inventory is None else fetched
    available_nodes, available_models, nodes_checked, models_checked, source, inventory_error = _inventory_sets(inventory, fetched)

    if kind in ("workflow", "node_config") and nodes_checked:
        missing_nodes = [node_type for node_type in node_types if node_type not in available_nodes]
    if kind in ("workflow", "node_config") and models_checked:
        for reference in model_refs:
            # Remote object_info uses loader field names, while local inventory
            # uses ComfyUI subdirectory names.  Accept either representation.
            choices = available_models.get(reference["field"], set()) | available_models.get(reference["subdirectory"], set())
            if reference["filename"] not in choices:
                missing_models.append(reference)
    elif kind in ("workflow", "node_config") and (node_types or model_refs):
        unavailable = []
        if node_types and not nodes_checked:
            unavailable.append("nodes")
        if model_refs and not models_checked:
            unavailable.append("models")
        warnings.append(f"ComfyUI resource inventory is unavailable for {', '.join(unavailable)}")

    if missing_nodes:
        warnings.append("Some ComfyUI node types are not installed")
    if missing_models:
        warnings.append("Some workflow models are not available in ComfyUI")
    if missing_generators:
        warnings.append("Some generator drivers are not registered")
    if inventory_error and source != "provided":
        warnings.append(f"Resource inventory probe: {inventory_error}")

    incomplete = bool(missing_nodes or missing_models or missing_generators)
    inventory_checked = nodes_checked and (models_checked or not model_refs)
    status = "invalid" if errors else "incomplete" if incomplete else "valid" if inventory_checked or kind in ("prompt", "generator_group") else "unchecked"
    return {
        "status": status,
        "complete": not errors and not incomplete and status == "valid",
        "errors": errors,
        "warnings": warnings,
        "resource_inventory": {
            "checked": inventory_checked,
            "source": source,
            "error": inventory_error,
        },
        "node_types": node_types,
        "model_references": model_refs,
        "variables": variables,
        "missing_nodes": missing_nodes,
        "missing_models": missing_models,
        "missing_generators": missing_generators,
    }


def _summary(template: dict[str, Any]) -> dict[str, Any]:
    versions = template.get("versions", [])
    current = next((item for item in versions if item.get("version") == template.get("current_version")), None)
    validation = current.get("validation", {}) if isinstance(current, dict) else {}
    return {
        "id": template.get("id"),
        "name": template.get("name"),
        "kind": template.get("kind"),
        "description": template.get("description", ""),
        "current_version": template.get("current_version", 0),
        "version_count": len(versions),
        "project_bindings": template.get("project_bindings", []),
        "validation": validation,
        "created_at": template.get("created_at", ""),
        "updated_at": template.get("updated_at", ""),
    }


def _normalize_import(request: TemplateImportRequest) -> tuple[str, TemplateKind, str, Any, str | None, list[str], dict[str, Any], ResourceInventoryInput | None]:
    source = request.template if isinstance(request.template, dict) else {}
    name = (request.name or source.get("name") or "").strip()
    kind = request.kind or source.get("kind")
    payload = request.payload if request.payload is not None else source.get("payload")
    description = request.description or str(source.get("description") or "")
    template_id = request.template_id or source.get("id")
    project_ids = list(request.project_ids)
    if request.project_id:
        project_ids.append(request.project_id)
    project_ids.extend(value for value in source.get("project_ids", []) if isinstance(value, str))
    metadata = dict(source.get("metadata", {})) if isinstance(source.get("metadata"), dict) else {}
    metadata.update(request.metadata)
    if not name:
        raise HTTPException(status_code=422, detail="Template name is required")
    if kind not in {"workflow", "prompt", "node_config", "generator_group"}:
        raise HTTPException(status_code=422, detail="Template kind must be workflow, prompt, node_config, or generator_group")
    return name, kind, description, payload, template_id, sorted(set(project_ids)), metadata, request.inventory


def _share_sanitize(value: Any, *, key: str = "", counters: dict[str, int] | None = None) -> Any:
    """Remove credentials, local paths and embedded media from a share payload."""

    counters = counters if counters is not None else {"paths": 0, "embedded_blobs": 0}
    normalized_key = key.strip().lower().replace("-", "_")
    if normalized_key in _EMBEDDED_BLOB_KEYS and isinstance(value, str) and len(value) > 512:
        counters["embedded_blobs"] += 1
        return "[MEDIA_OR_BLOB_REDACTED]"
    if normalized_key in _SHARE_PATH_KEYS or normalized_key.endswith("_path") or normalized_key.endswith("_paths"):
        counters["paths"] += 1
        return ["[PATH_REDACTED]"] if isinstance(value, list) else "[PATH_REDACTED]"
    if isinstance(value, dict):
        safe = {str(name): _share_sanitize(item, key=str(name), counters=counters) for name, item in value.items()}
        return redact_sensitive(safe)
    if isinstance(value, list):
        return [_share_sanitize(item, key=key, counters=counters) for item in value]
    if isinstance(value, tuple):
        return [_share_sanitize(item, key=key, counters=counters) for item in value]
    if isinstance(value, str):
        safe = redact_sensitive(value)
        if isinstance(safe, str) and _ABSOLUTE_PATH_RE.search(safe):
            counters["paths"] += 1
            return _ABSOLUTE_PATH_RE.sub("[PATH_REDACTED]", safe)
        return safe
    return value


def _share_version(value: Any) -> tuple[int, ...]:
    if not isinstance(value, str):
        return ()
    try:
        return tuple(int(part) for part in value.split(".") if part.isdigit())
    except ValueError:
        return ()


def _share_hash(package: dict[str, Any]) -> str:
    canonical = json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _share_dependencies(kind: TemplateKind, payload: Any, validation: dict[str, Any]) -> dict[str, Any]:
    return {
        "node_types": sorted(set(validation.get("node_types", []))),
        "models": validation.get("model_references", []),
        "generators": sorted(set(_generator_ids(payload))) if kind == "generator_group" else [],
        "media_files": [],
        "media_included": False,
    }


def _build_share_package(template: dict[str, Any]) -> dict[str, Any]:
    current = next(
        (version for version in template.get("versions", []) if version.get("version") == template.get("current_version")),
        None,
    )
    if current is None:
        raise HTTPException(status_code=500, detail="Template has no current version")
    counters = {"paths": 0, "embedded_blobs": 0}
    payload = _share_sanitize(current.get("payload"), counters=counters)
    metadata = _share_sanitize(template.get("metadata", {}), counters=counters)
    validation = _share_sanitize(current.get("validation", {}), counters=counters)
    if not isinstance(validation, dict):
        validation = {}
    package = {
        "format": SHARE_FORMAT,
        "schema_version": SHARE_SCHEMA_VERSION,
        "exported_at": _now(),
        "compatibility": {
            "app_version": APP_VERSION,
            "min_app_version": APP_VERSION,
            "template_schema_version": TEMPLATE_SCHEMA_VERSION,
        },
        "privacy": {
            "media_included": False,
            "credentials_redacted": True,
            "paths_redacted": True,
        },
        "template": {
            "id": template.get("id"),
            "name": template.get("name", ""),
            "kind": template.get("kind"),
            "description": template.get("description", ""),
            "version": current.get("version"),
            "metadata": metadata,
            "payload": payload,
            "validation": validation,
        },
        "dependencies": {
            "node_types": validation.get("node_types", []),
            "models": validation.get("model_references", []),
            "generators": sorted(set(_generator_ids(payload))) if template.get("kind") == "generator_group" else [],
            "media_files": [],
            "media_included": False,
        },
        "redaction": counters,
    }
    package["package_hash"] = _share_hash(package)
    return package


async def _preview_share_package(package: dict[str, Any], inventory: ResourceInventoryInput | None = None) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    package_for_hash = dict(package)
    supplied_hash = package_for_hash.pop("package_hash", None)
    calculated_hash = _share_hash(package_for_hash)
    if supplied_hash and supplied_hash != calculated_hash:
        warnings.append("Share package hash does not match its contents")
    if package.get("format") != SHARE_FORMAT:
        errors.append(f"Unsupported share format; expected {SHARE_FORMAT}")
    if package.get("schema_version") != SHARE_SCHEMA_VERSION:
        errors.append(f"Unsupported share schema version: {package.get('schema_version')}")
    compatibility = package.get("compatibility") if isinstance(package.get("compatibility"), dict) else {}
    if compatibility.get("template_schema_version") != TEMPLATE_SCHEMA_VERSION:
        errors.append("Workflow template schema version is incompatible")
    min_app_version = _share_version(compatibility.get("min_app_version"))
    if min_app_version and min_app_version > _share_version(APP_VERSION):
        errors.append(f"Share package requires AI Movie Studio {compatibility.get('min_app_version')} or newer")
    privacy = package.get("privacy") if isinstance(package.get("privacy"), dict) else {}
    if privacy.get("media_included") is not False:
        errors.append("Share packages cannot contain media files")
    if privacy.get("credentials_redacted") is not True:
        errors.append("Share package credentials are not marked as redacted")
    if privacy.get("paths_redacted") is not True:
        errors.append("Share package paths are not marked as redacted")

    template = package.get("template") if isinstance(package.get("template"), dict) else {}
    name = str(template.get("name") or "").strip()
    kind = template.get("kind")
    payload = template.get("payload")
    if not name:
        errors.append("Share package template name is required")
    if kind not in {"workflow", "prompt", "node_config", "generator_group"}:
        errors.append("Share package template kind is invalid")
    safe_counters = {"paths": 0, "embedded_blobs": 0}
    safe_payload = _share_sanitize(payload, counters=safe_counters)
    payload_size = len(json.dumps(safe_payload, ensure_ascii=False, default=str).encode("utf-8"))
    if payload_size > MAX_SHARE_PAYLOAD_BYTES:
        errors.append(f"Share payload exceeds {MAX_SHARE_PAYLOAD_BYTES} bytes")
    validation: dict[str, Any] = {
        "status": "invalid", "complete": False, "errors": [], "warnings": [],
        "node_types": [], "model_references": [], "variables": [],
        "missing_nodes": [], "missing_models": [], "missing_generators": [],
        "resource_inventory": {"checked": False, "source": "not-run", "error": None},
    }
    if kind in {"workflow", "prompt", "node_config", "generator_group"}:
        validation = await validate_template_payload(kind, safe_payload, inventory)
        warnings.extend(validation.get("warnings", []))
        if validation.get("errors"):
            errors.extend(validation["errors"])
    if safe_counters["paths"] or safe_counters["embedded_blobs"]:
        warnings.append("The preview redacted path or embedded media-like values before import")
    dependencies = _share_dependencies(kind, safe_payload, validation) if kind in {"workflow", "prompt", "node_config", "generator_group"} else {}
    compatible = not any("incompatible" in error.lower() or "requires ai movie studio" in error.lower() for error in errors)
    importable = compatible and not errors
    status = "invalid" if errors else "incomplete" if validation.get("status") == "incomplete" else "ready"
    safe_template = {
        "id": template.get("id"),
        "name": name,
        "kind": kind,
        "description": str(template.get("description") or "")[:2000],
        "version": template.get("version"),
        "metadata": _share_sanitize(template.get("metadata", {})),
        "payload": safe_payload,
    }
    safe_package = {
        "format": package.get("format"),
        "schema_version": package.get("schema_version"),
        "compatibility": compatibility,
        "privacy": privacy,
        "template": safe_template,
        "dependencies": dependencies,
        "package_hash": calculated_hash,
    }
    return {
        "status": status,
        "compatible": compatible,
        "importable": importable,
        "errors": errors,
        "warnings": warnings,
        "template": safe_template,
        "dependencies": dependencies,
        "validation": validation,
        "privacy": privacy,
        "compatibility": compatibility,
        "redaction": safe_counters,
        "payload_bytes": payload_size,
        "package_hash": safe_package["package_hash"],
    }


@router.get("/templates")
async def list_templates(
    project_id: str | None = Query(default=None),
    kind: TemplateKind | None = Query(default=None),
):
    templates = _load_templates()
    if project_id:
        project_id = project_id.strip()
        templates = [
            template for template in templates
            if any(binding.get("project_id") == project_id for binding in template.get("project_bindings", []))
        ]
    if kind:
        templates = [template for template in templates if template.get("kind") == kind]
    return {"templates": [_summary(template) for template in templates]}


@router.post("/templates/validate")
async def validate_template(request: TemplateValidationRequest):
    return await validate_template_payload(request.kind, redact_sensitive(request.payload), request.inventory)


@router.post("/templates/import", status_code=201)
async def import_template(request: TemplateImportRequest):
    name, kind, description, payload, requested_id, project_ids, metadata, inventory = _normalize_import(request)
    safe_payload = redact_sensitive(payload)
    validation = await validate_template_payload(kind, safe_payload, inventory)
    if validation["errors"]:
        raise HTTPException(status_code=422, detail={"message": "Template payload is invalid", "validation": validation})
    for project_id in project_ids:
        _validate_project_id(project_id)

    async with _TEMPLATE_LOCK:
        template_id = _safe_template_id(requested_id) if requested_id else _slugify(name)
        if not requested_id:
            candidate = template_id
            suffix = 2
            while _template_path(candidate).exists():
                candidate = f"{template_id}-{suffix}"
                suffix += 1
            template_id = candidate
        existing = _load_template(template_id) if _template_path(template_id).exists() else None
        now = _now()
        if existing is not None:
            if existing.get("kind") != kind:
                raise HTTPException(status_code=409, detail="Existing template kind cannot be changed")
            version = max((int(item.get("version", 0)) for item in existing.get("versions", [])), default=0) + 1
            existing["versions"].append({
                "version": version,
                "created_at": now,
                "payload": safe_payload,
                "validation": validation,
                "source": "import",
            })
            existing["current_version"] = version
            existing["name"] = name
            existing["description"] = description
            existing["metadata"] = redact_sensitive(metadata)
            existing["updated_at"] = now
            template = existing
            created = False
        else:
            template = {
                "schema_version": TEMPLATE_SCHEMA_VERSION,
                "id": template_id,
                "name": name,
                "kind": kind,
                "description": description,
                "metadata": redact_sensitive(metadata),
                "current_version": 1,
                "versions": [{
                    "version": 1,
                    "created_at": now,
                    "payload": safe_payload,
                    "validation": validation,
                    "source": "import",
                }],
                "project_bindings": [],
                "created_at": now,
                "updated_at": now,
            }
            created = True
        for project_id in project_ids:
            if not any(binding.get("project_id") == project_id for binding in template["project_bindings"]):
                template["project_bindings"].append({"project_id": project_id, "alias": "", "bound_at": now})
        _save_template(template)
    return {"created": created, "template": template, "summary": _summary(template), "validation": validation}


@router.get("/templates/{template_id}")
async def get_template(template_id: str):
    return _load_template(template_id)


@router.get("/templates/{template_id}/export")
async def export_template(template_id: str):
    template = _load_template(template_id)
    current = next(
        (version for version in template.get("versions", []) if version.get("version") == template.get("current_version")),
        None,
    )
    if current is None:
        raise HTTPException(status_code=500, detail="Template has no current version")
    return {
        "format": "ai-movie-studio-template",
        "schema_version": TEMPLATE_SCHEMA_VERSION,
        "exported_at": _now(),
        "template": {
            "id": template["id"],
            "name": template["name"],
            "kind": template["kind"],
            "description": template.get("description", ""),
            "metadata": redact_sensitive(template.get("metadata", {})),
            "version": current["version"],
            "payload": redact_sensitive(current.get("payload")),
            "validation": current.get("validation", {}),
        },
    }


@router.get("/templates/{template_id}/share")
async def export_share_template(template_id: str):
    """Export a credential-, path- and media-safe share package."""

    return _build_share_package(_load_template(template_id))


@router.post("/templates/share/preview")
async def preview_share_template(request: SharePreviewRequest):
    """Validate a share package without writing it to the repository."""

    return await _preview_share_package(request.package, request.inventory)


@router.post("/templates/share/import", status_code=201)
async def import_share_template(request: ShareImportRequest):
    """Import a previously previewed share package as a new template/version."""

    preview = await _preview_share_package(request.package, request.inventory)
    if not preview["importable"]:
        status_code = 409 if not preview["compatible"] else 422
        raise HTTPException(
            status_code=status_code,
            detail={"message": "Share package cannot be imported", "preview": preview},
        )
    template = preview["template"]
    result = await import_template(TemplateImportRequest(
        name=request.name or template["name"],
        kind=template["kind"],
        description=template.get("description", ""),
        payload=template.get("payload"),
        template_id=request.template_id,
        project_id=request.project_id,
        metadata={
            "share_package_hash": preview["package_hash"],
            "share_source_template_id": template.get("id"),
            "share_privacy": preview["privacy"],
        },
        inventory=request.inventory,
    ))
    result["share_preview"] = preview
    return result


@router.post("/templates/{template_id}/versions", status_code=201)
async def create_template_version(template_id: str, request: TemplateVersionRequest):
    safe_payload = redact_sensitive(request.payload)
    async with _TEMPLATE_LOCK:
        template = _load_template(template_id)
        validation = await validate_template_payload(template["kind"], safe_payload, request.inventory)
        if validation["errors"]:
            raise HTTPException(status_code=422, detail={"message": "Template payload is invalid", "validation": validation})
        version = max((int(item.get("version", 0)) for item in template.get("versions", [])), default=0) + 1
        now = _now()
        template["versions"].append({
            "version": version,
            "created_at": now,
            "payload": safe_payload,
            "validation": validation,
            "source": "version",
        })
        template["current_version"] = version
        template["updated_at"] = now
        _save_template(template)
    return {"template": template, "version": version, "validation": validation}


@router.post("/templates/{template_id}/bindings", status_code=201)
async def bind_template(template_id: str, request: TemplateBindingRequest):
    project_id = _validate_project_id(request.project_id)
    async with _TEMPLATE_LOCK:
        template = _load_template(template_id)
        now = _now()
        binding = next((item for item in template["project_bindings"] if item.get("project_id") == project_id), None)
        if binding is None:
            binding = {"project_id": project_id, "alias": request.alias.strip(), "bound_at": now}
            template["project_bindings"].append(binding)
        else:
            binding["alias"] = request.alias.strip()
            binding["updated_at"] = now
        template["updated_at"] = now
        _save_template(template)
    return {"template": template, "binding": binding}


@router.delete("/templates/{template_id}/bindings/{project_id}")
async def unbind_template(template_id: str, project_id: str):
    _validate_project_id(project_id)
    async with _TEMPLATE_LOCK:
        template = _load_template(template_id)
        before = len(template["project_bindings"])
        template["project_bindings"] = [item for item in template["project_bindings"] if item.get("project_id") != project_id]
        if len(template["project_bindings"]) == before:
            raise HTTPException(status_code=404, detail="Template project binding not found")
        template["updated_at"] = _now()
        _save_template(template)
    return {"template": template, "project_id": project_id}


@router.delete("/templates/{template_id}")
async def delete_template(template_id: str):
    async with _TEMPLATE_LOCK:
        path = _template_path(template_id)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Template '{template_id}' not found")
        try:
            path.unlink()
        except OSError as exc:
            raise HTTPException(status_code=500, detail="Could not delete workflow template") from exc
    return {"status": "deleted", "template_id": template_id}
