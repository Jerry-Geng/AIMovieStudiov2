"""Reusable, snapshot-based director templates.

Director templates are deliberately separate from live project canvas files.
Creating a template or a project instance copies the graph and its metadata;
there is no live pointer back to the source project.  This makes it safe to
update a template after a project has already been instantiated.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api import routes_canvas
from core.security import redact_sensitive


router = APIRouter()

VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
TEMPLATES_DIR = VAULT_DIR / "__director_templates__"
TEMPLATE_SCHEMA_VERSION = 1
_TEMPLATE_LOCK = asyncio.Lock()
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")


class DirectorTemplateCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=2_000)
    source_project_id: str = Field(min_length=1, max_length=128)
    node_ids: list[str] = Field(default_factory=list, max_length=2_000)
    asset_ids: list[str] = Field(default_factory=list, max_length=2_000)


class DirectorTemplateVersionRequest(BaseModel):
    source_project_id: str = Field(min_length=1, max_length=128)
    node_ids: list[str] = Field(default_factory=list, max_length=2_000)
    asset_ids: list[str] = Field(default_factory=list, max_length=2_000)
    description: str | None = Field(default=None, max_length=2_000)


class DirectorTemplateInstantiateRequest(BaseModel):
    target_project_id: str = Field(min_length=1, max_length=128)
    version: int | None = Field(default=None, ge=1)
    asset_mapping: dict[str, str] = Field(default_factory=dict)
    shot_mapping: dict[str, str] = Field(default_factory=dict)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_id(value: str) -> str:
    value = value.strip()
    if not _ID_RE.fullmatch(value):
        raise HTTPException(status_code=400, detail="Invalid director template id")
    return value


def _slug(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_-").lower()
    return value[:108] or "director_template"


def _template_path(template_id: str) -> Path:
    template_id = _safe_id(template_id)
    root = TEMPLATES_DIR.resolve()
    path = (root / f"{template_id}.json").resolve()
    if path.parent != root:
        raise HTTPException(status_code=400, detail="Invalid director template id")
    return path


def _project_dir(project_id: str) -> Path:
    value = project_id.strip()
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project = (root / value).resolve()
    if project.parent != root or not project.is_dir():
        raise HTTPException(status_code=404, detail=f"Project '{value}' not found")
    return project


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return copy.deepcopy(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Invalid project data: {path.name}") from exc


def _save_json(path: Path, payload: Any) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(payload, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Could not save {path.name}") from exc


def _load_template(template_id: str) -> dict[str, Any]:
    path = _template_path(template_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Director template '{template_id}' not found")
    try:
        template = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Director template repository contains invalid JSON") from exc
    if not isinstance(template, dict) or template.get("schema_version") != TEMPLATE_SCHEMA_VERSION:
        raise HTTPException(status_code=500, detail="Director template schema is invalid")
    return template


def _load_templates() -> list[dict[str, Any]]:
    if not TEMPLATES_DIR.exists():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            template = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(template, dict) and template.get("schema_version") == TEMPLATE_SCHEMA_VERSION:
            result.append(template)
    return result


def _save_template(template: dict[str, Any]) -> None:
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    _save_json(_template_path(str(template["id"])), template)


def _summary(template: dict[str, Any]) -> dict[str, Any]:
    versions = template.get("versions", [])
    return {
        "id": template.get("id"),
        "name": template.get("name"),
        "description": template.get("description", ""),
        "current_version": template.get("current_version", 0),
        "version_count": len(versions),
        "source_project_id": template.get("source_project_id"),
        "asset_reference_count": len((versions[-1] if versions else {}).get("asset_references", [])),
        "created_at": template.get("created_at", ""),
        "updated_at": template.get("updated_at", ""),
    }


def _walk_reference_ids(value: Any, key: str = "", asset_ids: set[str] | None = None) -> set[str]:
    asset_ids = asset_ids if asset_ids is not None else set()
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            if isinstance(child_value, str) and (
                child_key == "asset_id"
                or child_key.endswith("_asset_id")
                or child_key in {"hero_cast_id", "location_id", "prop_id"}
            ):
                asset_ids.add(child_value)
            elif isinstance(child_value, list) and (
                child_key == "asset_ids" or child_key.endswith("_asset_ids")
            ):
                asset_ids.update(item for item in child_value if isinstance(item, str))
            _walk_reference_ids(child_value, child_key, asset_ids)
    elif isinstance(value, list):
        for item in value:
            _walk_reference_ids(item, key, asset_ids)
    return asset_ids


def _asset_snapshot(asset: dict[str, Any], source_project_id: str) -> dict[str, Any]:
    allowed = (
        "id", "type", "name", "version", "status", "primary_image", "thumbnail",
        "character_sheet_path", "use_character_sheet_for_generation", "tags", "description",
        "generation_prompt", "character_data", "location_data", "created_at", "updated_at",
    )
    snapshot = {key: copy.deepcopy(asset.get(key)) for key in allowed if key in asset}
    snapshot["source_project_id"] = source_project_id
    return redact_sensitive(snapshot)


async def _build_snapshot(
    source_project_id: str,
    node_ids: list[str],
    asset_ids: list[str],
) -> dict[str, Any]:
    _project_dir(source_project_id)
    # Use the same schema migration and validation as the live canvas endpoint.
    source_canvas = await routes_canvas.get_canvas_state(source_project_id)
    canvas = source_canvas.model_dump(mode="json")
    graph = canvas["graph"]
    all_nodes = {node["id"]: node for node in graph.get("nodes", [])}
    selected_ids = set(node_ids) if node_ids else set(all_nodes)
    missing_nodes = sorted(selected_ids - set(all_nodes))
    if missing_nodes:
        raise HTTPException(status_code=422, detail={"message": "Unknown source canvas nodes", "node_ids": missing_nodes})
    graph["nodes"] = [node for node in graph.get("nodes", []) if node["id"] in selected_ids]
    graph["connections"] = [
        connection for connection in graph.get("connections", [])
        if connection["source_node_id"] in selected_ids and connection["target_node_id"] in selected_ids
    ]
    # Active jobs are not reusable template content.  Keep media references
    # only when they represent asset inputs; generated output pointers would
    # otherwise make a new project depend on the source project's files.
    graph["runs"] = []
    graph["media_references"] = [
        reference for reference in graph.get("media_references", [])
        if reference.get("kind") == "asset"
    ]
    graph["schema_version"] = 1

    source_assets = _load_json(_project_dir(source_project_id) / "assets.json", [])
    if not isinstance(source_assets, list):
        raise HTTPException(status_code=500, detail="Project assets.json is invalid")
    asset_map = {str(asset.get("id")): asset for asset in source_assets if isinstance(asset, dict) and asset.get("id")}
    requested_assets = set(asset_ids)
    requested_assets.update(reference.get("source_id") for reference in graph["media_references"] if reference.get("source_id"))
    requested_assets.update(_walk_reference_ids(graph))
    unknown_assets = sorted(requested_assets - set(asset_map))
    if unknown_assets:
        raise HTTPException(status_code=422, detail={"message": "Unknown source project assets", "asset_ids": unknown_assets})
    asset_references = [
        {
            "template_ref_id": f"asset-ref-{uuid.uuid4().hex}",
            "source_asset_id": asset_id,
            "asset": _asset_snapshot(asset_map[asset_id], source_project_id),
        }
        for asset_id in sorted(requested_assets)
    ]
    source_project_meta = _load_json(_project_dir(source_project_id) / "project.json", {})
    return redact_sensitive({
        "source_project_id": source_project_id,
        "source_project_name": source_project_meta.get("name", source_project_id) if isinstance(source_project_meta, dict) else source_project_id,
        "canvas": canvas,
        "asset_references": asset_references,
        "created_at": _now(),
    })


def _asset_path_for(snapshot: dict[str, Any], target_asset: dict[str, Any] | None) -> str | None:
    if not target_asset:
        return None
    source_path = snapshot.get("primary_image") or snapshot.get("thumbnail")
    target_path = target_asset.get("primary_image") or target_asset.get("thumbnail")
    return target_path if source_path and target_path else None


def _replace_references(
    value: Any,
    *,
    source_project_id: str,
    target_project_id: str,
    template_id: str,
    asset_mapping: dict[str, str],
    asset_placeholders: dict[str, str],
    shot_mapping: dict[str, str],
    unresolved: list[dict[str, str]],
    path_mapping: dict[str, str],
    key: str = "",
) -> Any:
    def asset_token(source_id: str) -> str:
        if source_id in asset_mapping:
            return asset_mapping[source_id]
        placeholder = asset_placeholders.setdefault(source_id, f"template-asset:{template_id}:{source_id}")
        item = {"kind": "asset", "source_id": source_id, "placeholder": placeholder, "reason": "asset mapping required"}
        if item not in unresolved:
            unresolved.append(item)
        return placeholder

    def shot_token(source_id: str) -> str:
        if source_id in shot_mapping:
            return shot_mapping[source_id]
        placeholder = f"template-shot:{template_id}:{source_id}"
        item = {"kind": "shot", "source_id": source_id, "placeholder": placeholder, "reason": "shot mapping required"}
        if item not in unresolved:
            unresolved.append(item)
        return placeholder

    if isinstance(value, dict):
        return {
            child_key: _replace_references(
                child_value,
                source_project_id=source_project_id,
                target_project_id=target_project_id,
                template_id=template_id,
                asset_mapping=asset_mapping,
                asset_placeholders=asset_placeholders,
                shot_mapping=shot_mapping,
                unresolved=unresolved,
                path_mapping=path_mapping,
                key=child_key,
            )
            for child_key, child_value in value.items()
        }
    if isinstance(value, list):
        if key == "asset_ids" or key.endswith("_asset_ids"):
            return [asset_token(item) if isinstance(item, str) else item for item in value]
        if key == "shot_ids" or key.endswith("_shot_ids"):
            return [shot_token(item) if isinstance(item, str) else item for item in value]
        return [
            _replace_references(
                item,
                source_project_id=source_project_id,
                target_project_id=target_project_id,
                template_id=template_id,
                asset_mapping=asset_mapping,
                asset_placeholders=asset_placeholders,
                shot_mapping=shot_mapping,
                unresolved=unresolved,
                path_mapping=path_mapping,
                key=key,
            )
            for item in value
        ]
    if not isinstance(value, str):
        return value
    if key == "project_id" and value == source_project_id:
        return target_project_id
    if key == "shot_id" or key.endswith("_shot_id"):
        return shot_token(value)
    if key == "asset_id" or key.endswith("_asset_id") or key in {"hero_cast_id", "location_id", "prop_id"}:
        return asset_token(value)
    if key == "source_id" and value in asset_mapping:
        return asset_mapping[value]
    if key == "source_id" and value in shot_mapping:
        return shot_mapping[value]
    if key.endswith("_path") or key == "path":
        return path_mapping.get(value, value if not value.startswith(f"/assets/{source_project_id}/") else f"template://{template_id}/asset-path")
    if key == "reference_image_paths":
        return path_mapping.get(value, value)
    return value


def _map_value_list(
    value: Any,
    source_project_id: str,
    target_project_id: str,
    template_id: str,
    asset_mapping: dict[str, str],
    asset_placeholders: dict[str, str],
    shot_mapping: dict[str, str],
    unresolved: list[dict[str, str]],
    path_mapping: dict[str, str],
    key: str,
) -> Any:
    return _replace_references(
        value,
        source_project_id=source_project_id,
        target_project_id=target_project_id,
        template_id=template_id,
        asset_mapping=asset_mapping,
        asset_placeholders=asset_placeholders,
        shot_mapping=shot_mapping,
        unresolved=unresolved,
        path_mapping=path_mapping,
        key=key,
    )


async def _instantiate_snapshot(
    template_id: str,
    version: dict[str, Any],
    request: DirectorTemplateInstantiateRequest,
) -> dict[str, Any]:
    target_dir = _project_dir(request.target_project_id)
    snapshot = version.get("snapshot")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("canvas"), dict):
        raise HTTPException(status_code=500, detail="Director template snapshot is invalid")
    source_project_id = str(snapshot.get("source_project_id") or "")
    asset_snapshots = snapshot.get("asset_references", [])
    target_assets = _load_json(target_dir / "assets.json", [])
    target_asset_map = {
        str(item.get("id")): item for item in target_assets
        if isinstance(item, dict) and item.get("id")
    }
    for source_id, target_id in request.asset_mapping.items():
        if target_id not in target_asset_map:
            raise HTTPException(status_code=422, detail=f"Target asset '{target_id}' not found")
    target_shots = _load_json(target_dir / "shots.json", [])
    target_shot_ids = {str(item.get("id")) for item in target_shots if isinstance(item, dict) and item.get("id")}
    for source_id, target_id in request.shot_mapping.items():
        if target_id not in target_shot_ids:
            raise HTTPException(status_code=422, detail=f"Target shot '{target_id}' not found")

    asset_mapping = dict(request.asset_mapping)
    asset_placeholders: dict[str, str] = {}
    path_mapping: dict[str, str] = {}
    for reference in asset_snapshots if isinstance(asset_snapshots, list) else []:
        if not isinstance(reference, dict):
            continue
        source_id = str(reference.get("source_asset_id") or "")
        asset = reference.get("asset") if isinstance(reference.get("asset"), dict) else {}
        target_asset = target_asset_map.get(asset_mapping.get(source_id, ""))
        target_path = _asset_path_for(asset, target_asset)
        if target_path:
            for source_path in (asset.get("primary_image"), asset.get("thumbnail")):
                if isinstance(source_path, str):
                    path_mapping[source_path] = target_path

    unresolved: list[dict[str, str]] = []
    source_canvas = routes_canvas.CanvasState.model_validate(snapshot["canvas"])
    instance_tag = uuid.uuid4().hex[:10]
    prefix = f"tmpl-{instance_tag}"
    node_map = {node.id: f"{prefix}-node-{index}" for index, node in enumerate(source_canvas.graph.nodes)}
    connection_map = {connection.id: f"{prefix}-edge-{index}" for index, connection in enumerate(source_canvas.graph.connections)}
    media_map = {reference.id: f"{prefix}-ref-{index}" for index, reference in enumerate(source_canvas.graph.media_references)}
    transformed_nodes = []
    for node in source_canvas.graph.nodes:
        payload = node.model_dump(mode="json")
        payload["id"] = node_map[node.id]
        payload["config"] = _replace_references(
            payload.get("config", {}), source_project_id=source_project_id,
            target_project_id=request.target_project_id, template_id=template_id,
            asset_mapping=asset_mapping, asset_placeholders=asset_placeholders,
            shot_mapping=request.shot_mapping, unresolved=unresolved, path_mapping=path_mapping,
        )
        transformed_nodes.append(payload)
    transformed_connections = []
    for connection in source_canvas.graph.connections:
        payload = connection.model_dump(mode="json")
        payload["id"] = connection_map[connection.id]
        payload["source_node_id"] = node_map[connection.source_node_id]
        payload["target_node_id"] = node_map[connection.target_node_id]
        transformed_connections.append(payload)
    transformed_refs = []
    for reference in source_canvas.graph.media_references:
        payload = reference.model_dump(mode="json")
        payload["id"] = media_map[reference.id]
        if reference.kind == "asset":
            payload["source_id"] = _map_value_list(
                reference.source_id, source_project_id, request.target_project_id, template_id,
                asset_mapping, asset_placeholders, request.shot_mapping, unresolved, path_mapping, "asset_id",
            )
            payload["url"] = path_mapping.get(reference.url, None) if reference.url else None
        payload["snapshot"] = _replace_references(
            payload.get("snapshot", {}), source_project_id=source_project_id,
            target_project_id=request.target_project_id, template_id=template_id,
            asset_mapping=asset_mapping, asset_placeholders=asset_placeholders,
            shot_mapping=request.shot_mapping, unresolved=unresolved, path_mapping=path_mapping,
        )
        transformed_refs.append(payload)

    target_canvas = await routes_canvas.get_canvas_state(request.target_project_id)
    target_dump = target_canvas.model_dump(mode="json")
    merged_graph = {
        **target_dump["graph"],
        "nodes": [*target_dump["graph"].get("nodes", []), *transformed_nodes],
        "connections": [*target_dump["graph"].get("connections", []), *transformed_connections],
        "media_references": [*target_dump["graph"].get("media_references", []), *transformed_refs],
        "runs": target_dump["graph"].get("runs", []),
    }
    positions = dict(target_dump.get("positions", {}))
    source_positions = snapshot["canvas"].get("positions", {})
    for old_id, new_id in node_map.items():
        position = source_positions.get(f"graph:{old_id}")
        if isinstance(position, dict):
            positions[f"graph:{new_id}"] = position
    source_notes = [note for note in snapshot["canvas"].get("notes", []) if isinstance(note, dict)]
    note_map = {str(note.get("id")): f"{prefix}-note-{index}" for index, note in enumerate(source_notes)}
    notes = [*target_dump.get("notes", [])]
    for index, note in enumerate(source_notes):
        if isinstance(note, dict):
            notes.append({**note, "id": note_map[str(note.get("id"))]})
    edges = [*target_dump.get("edges", [])]
    for index, edge in enumerate(snapshot["canvas"].get("edges", [])):
        if not isinstance(edge, dict):
            continue
        def remap_flow_id(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            if value.startswith("graph:") and value[6:] in node_map:
                return f"graph:{node_map[value[6:]]}"
            if value.startswith("note:") and value[5:] in note_map:
                return f"note:{note_map[value[5:]]}"
            return value
        edges.append({
            **edge,
            "id": f"{prefix}-edge-ui-{index}",
            "source": remap_flow_id(edge.get("source")),
            "target": remap_flow_id(edge.get("target")),
        })
    groups = [*target_dump.get("groups", [])]
    for index, group in enumerate(snapshot["canvas"].get("groups", [])):
        if not isinstance(group, dict):
            continue
        groups.append({
            **group,
            "id": f"{prefix}-group-{index}",
            "node_ids": [node_map[node_id] for node_id in group.get("node_ids", []) if node_id in node_map],
        })
    new_state = routes_canvas.CanvasState.model_validate({
        **target_dump,
        "graph": merged_graph,
        "positions": positions,
        "notes": notes,
        "edges": edges,
        "groups": groups,
    })
    await routes_canvas.save_canvas_state(request.target_project_id, new_state)
    instance = {
        "id": f"instance-{uuid.uuid4().hex}",
        "template_id": template_id,
        "template_version": version.get("version"),
        "target_project_id": request.target_project_id,
        "created_at": _now(),
        "asset_mapping": asset_mapping,
        "shot_mapping": request.shot_mapping,
        "unresolved_references": unresolved,
        "node_ids": list(node_map.values()),
    }
    instance_path = target_dir / "director_template_instances.json"
    instances = _load_json(instance_path, [])
    if not isinstance(instances, list):
        raise HTTPException(status_code=500, detail="Project director_template_instances.json is invalid")
    instances.append(instance)
    _save_json(instance_path, instances)
    return {"instance": instance, "canvas": new_state, "summary": {"nodes_added": len(transformed_nodes), "connections_added": len(transformed_connections), "unresolved_references": len(unresolved)}}


async def _create_template_version(
    template_id: str,
    source_project_id: str,
    node_ids: list[str],
    asset_ids: list[str],
    description: str | None = None,
) -> dict[str, Any]:
    snapshot = await _build_snapshot(source_project_id, node_ids, asset_ids)
    template = _load_template(template_id)
    version = max((int(item.get("version", 0)) for item in template.get("versions", [])), default=0) + 1
    now = _now()
    template["versions"].append({
        "version": version,
        "created_at": now,
        "source_project_id": source_project_id,
        "snapshot": snapshot,
    })
    template["current_version"] = version
    if description is not None:
        template["description"] = description
    template["updated_at"] = now
    _save_template(template)
    return template


@router.get("")
@router.get("/")
async def list_director_templates():
    return {"templates": [_summary(template) for template in _load_templates()]}


@router.post("", status_code=201)
@router.post("/", status_code=201)
async def create_director_template(request: DirectorTemplateCreateRequest):
    source_project_id = request.source_project_id.strip()
    snapshot = await _build_snapshot(source_project_id, request.node_ids, request.asset_ids)
    template_id = _slug(request.name)
    async with _TEMPLATE_LOCK:
        candidate = template_id
        suffix = 2
        while _template_path(candidate).exists():
            candidate = f"{template_id}-{suffix}"
            suffix += 1
        now = _now()
        template = {
            "schema_version": TEMPLATE_SCHEMA_VERSION,
            "id": candidate,
            "name": request.name.strip(),
            "description": request.description.strip(),
            "source_project_id": source_project_id,
            "current_version": 1,
            "versions": [{
                "version": 1,
                "created_at": now,
                "source_project_id": source_project_id,
                "snapshot": snapshot,
            }],
            "created_at": now,
            "updated_at": now,
        }
        _save_template(template)
    return {"template": template, "summary": _summary(template)}


@router.get("/{template_id}")
async def get_director_template(template_id: str):
    return _load_template(template_id)


@router.post("/{template_id}/versions", status_code=201)
async def add_director_template_version(template_id: str, request: DirectorTemplateVersionRequest):
    async with _TEMPLATE_LOCK:
        template = await _create_template_version(
            template_id, request.source_project_id.strip(), request.node_ids, request.asset_ids, request.description,
        )
    return {"template": template, "summary": _summary(template), "version": template["current_version"]}


@router.post("/{template_id}/instantiate", status_code=201)
async def instantiate_director_template(template_id: str, request: DirectorTemplateInstantiateRequest):
    template = _load_template(template_id)
    version_number = request.version or template.get("current_version")
    version = next((item for item in template.get("versions", []) if item.get("version") == version_number), None)
    if version is None:
        raise HTTPException(status_code=404, detail=f"Director template version '{version_number}' not found")
    async with _TEMPLATE_LOCK:
        return await _instantiate_snapshot(template_id, version, request)


@router.delete("/{template_id}")
async def delete_director_template(template_id: str):
    async with _TEMPLATE_LOCK:
        path = _template_path(template_id)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Director template '{template_id}' not found")
        path.unlink()
    return {"status": "deleted", "template_id": template_id}
