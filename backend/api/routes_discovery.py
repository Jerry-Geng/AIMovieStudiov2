"""Project-local discovery across assets, world cards, templates, and mappings.

The discovery API only reads metadata and file stat information.  It never
opens media files while searching.  Explicit template import is the only
operation that reads a mapped JSON file, and it goes through the existing
credential/path-redacting template repository.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from api import routes_scenes, routes_shots, routes_sync, routes_workflow_templates
from core.schemas.scene import SceneAssetRef
from core.security import redact_sensitive
from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
TEMPLATES_DIR = VAULT_DIR / "__workflow_templates__"
MAX_RESULTS = 200
MAX_MAPPED_FILE_RESULTS = 1_000
MAX_TEMPLATE_IMPORT_BYTES = 8 * 1024 * 1024
_SEARCHABLE_EXTENSIONS = {
    ".json", ".yaml", ".yml", ".txt", ".md", ".fountain", ".srt", ".vtt", ".csv",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff",
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".wav", ".mp3", ".flac", ".ogg",
}


class DiscoveryResult(BaseModel):
    id: str
    kind: str
    title: str
    subtitle: str = ""
    description: str = ""
    project_id: str
    path: str | None = None
    size_bytes: int | None = None
    updated_at: str | None = None
    recent_at: str | None = None
    reference: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DiscoveryResponse(BaseModel):
    project_id: str
    query: str
    kind: str | None = None
    recent_only: bool = False
    total: int
    results: list[DiscoveryResult]


class DiscoveryRecentRequest(BaseModel):
    reference_id: str = Field(min_length=1, max_length=1_024)
    kind: str = Field(min_length=1, max_length=64)
    action: str = Field(default="open", min_length=1, max_length=64)


class DiscoveryBindRequest(BaseModel):
    reference_id: str = Field(min_length=1, max_length=1_024)
    target_type: Literal["scene", "shot"]
    target_id: str = Field(min_length=1, max_length=256)
    retention: Literal["fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"] = "fully_preserved"


class DiscoveryTemplateImportRequest(BaseModel):
    reference_id: str = Field(min_length=1, max_length=1_024)
    name: str | None = Field(default=None, max_length=256)
    kind: Literal["workflow", "prompt", "node_config", "generator_group"] | None = None


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id or "\x00" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_updated(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _query_matches(query: str, *values: Any) -> bool:
    if not query:
        return True
    needle = query.casefold()
    return needle in " ".join(str(value or "") for value in values).casefold()


def _load_recent(project_dir: Path) -> list[dict[str, str]]:
    payload = _read_json(project_dir / ".discovery" / "recent.json", {})
    entries = payload.get("entries", []) if isinstance(payload, dict) else []
    return [item for item in entries if isinstance(item, dict) and item.get("reference_id")]


def _save_recent(project_dir: Path, entries: list[dict[str, str]]) -> None:
    destination = project_dir / ".discovery" / "recent.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({"version": 1, "entries": entries[:100]}, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _mark_recent(project_dir: Path, reference_id: str, kind: str, action: str) -> dict[str, str]:
    entry = {"reference_id": reference_id, "kind": kind, "action": action, "used_at": _now()}
    previous = [item for item in _load_recent(project_dir) if item.get("reference_id") != reference_id]
    _save_recent(project_dir, [entry, *previous])
    return entry


def _asset_records(project_dir: Path) -> list[DiscoveryResult]:
    payload = _read_json(project_dir / "assets.json", [])
    assets = payload if isinstance(payload, list) else []
    results: list[DiscoveryResult] = []
    for asset in assets:
        if not isinstance(asset, dict) or not asset.get("id"):
            continue
        asset_id = str(asset["id"])
        version = asset.get("version", 1)
        results.append(DiscoveryResult(
            id=f"asset:{asset_id}",
            kind="asset",
            title=str(asset.get("name") or asset_id),
            subtitle=f"{asset.get('type', 'asset')} · v{version}",
            description=str(asset.get("description") or ""),
            project_id=str(asset.get("project_id") or project_dir.name),
            path=asset.get("folder_path") or asset.get("primary_image"),
            updated_at=_safe_updated(asset.get("updated_at") or asset.get("created_at")),
            reference={
                "kind": "asset",
                "asset_id": asset_id,
                "version": version,
                "primary_image": asset.get("primary_image"),
            },
            actions=["open", "bind_scene", "bind_shot"],
            metadata=redact_sensitive({
                "asset_type": asset.get("type"),
                "status": asset.get("status"),
                "tags": asset.get("tags", []),
                "version": version,
            }),
        ))
    return results


def _world_card_records(project_id: str) -> list[DiscoveryResult]:
    payload = _read_json(VAULT_DIR / "world_cards.json", [])
    cards = payload.get("cards", []) if isinstance(payload, dict) else payload
    results: list[DiscoveryResult] = []
    for card in cards if isinstance(cards, list) else []:
        if not isinstance(card, dict) or not card.get("id"):
            continue
        visible = card.get("scope") == "shared" or card.get("project_id") == project_id or project_id in (card.get("project_ids") or [])
        if not visible:
            continue
        card_id = str(card["id"])
        linked_asset_id = card.get("linked_asset_id")
        results.append(DiscoveryResult(
            id=f"world-card:{card_id}",
            kind="world_card",
            title=str(card.get("name") or card_id),
            subtitle=f"{card.get('kind', 'card')} · {card.get('scope', 'project')} · r{card.get('revision', 1)}",
            description=str(card.get("summary") or ""),
            project_id=project_id,
            updated_at=_safe_updated(card.get("updated_at")),
            reference={
                "kind": "world_card",
                "card_id": card_id,
                "revision": card.get("revision", 1),
                "linked_asset_id": linked_asset_id,
            },
            actions=["open", "bind_scene", "bind_shot"] if linked_asset_id else ["open"],
            metadata=redact_sensitive({
                "card_kind": card.get("kind"),
                "scope": card.get("scope"),
                "revision": card.get("revision", 1),
                "linked_asset_id": linked_asset_id,
            }),
        ))
    return results


def _template_records(project_id: str) -> list[DiscoveryResult]:
    results: list[DiscoveryResult] = []
    if not TEMPLATES_DIR.exists():
        return results
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        raw = _read_json(path, None)
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        current_version = raw.get("current_version", 1)
        versions = raw.get("versions", [])
        current = next((item for item in versions if isinstance(item, dict) and item.get("version") == current_version), {})
        validation = current.get("validation", {}) if isinstance(current, dict) else {}
        bound = any(binding.get("project_id") == project_id for binding in raw.get("project_bindings", []) if isinstance(binding, dict))
        results.append(DiscoveryResult(
            id=f"workflow-template:{raw['id']}",
            kind="workflow_template",
            title=str(raw.get("name") or raw["id"]),
            subtitle=f"{raw.get('kind', 'workflow')} · v{current_version}" + (" · 已绑定" if bound else ""),
            description=str(raw.get("description") or ""),
            project_id=project_id,
            path=str(path),
            updated_at=_safe_updated(raw.get("updated_at") or raw.get("created_at")),
            reference={"kind": "workflow_template", "template_id": str(raw["id"]), "version": current_version},
            actions=["open", "import", "bind_project"],
            metadata=redact_sensitive({
                "template_kind": raw.get("kind"),
                "version": current_version,
                "validation_status": validation.get("status") if isinstance(validation, dict) else None,
                "bound_to_project": bound,
            }),
        ))
    return results


def _load_mappings(project_dir: Path) -> list[dict[str, Any]]:
    payload = _read_json(project_dir / "sync_mappings.json", [])
    values = payload.get("mappings", []) if isinstance(payload, dict) else payload
    return [item for item in values if isinstance(item, dict) and item.get("id")]


def _mapping_records(project_id: str, mappings: list[dict[str, Any]]) -> list[DiscoveryResult]:
    results: list[DiscoveryResult] = []
    for mapping in mappings:
        mapping_id = str(mapping["id"])
        for root_kind, label in (("source", "源目录"), ("target", "目标目录")):
            root_value = mapping.get(f"{root_kind}_root")
            if not isinstance(root_value, str) or not root_value.strip():
                continue
            results.append(DiscoveryResult(
                id=f"mapping:{mapping_id}:{root_kind}",
                kind="mapping",
                title=f"{mapping.get('name', mapping_id)} · {label}",
                subtitle=f"{mapping.get('direction', 'bidirectional')} · {'启用' if mapping.get('enabled', True) else '停用'}",
                description="已配置的本地/NAS 映射目录；搜索时只读取文件名和 stat 元数据。",
                project_id=project_id,
                path=str(Path(root_value).expanduser()),
                updated_at=_safe_updated(mapping.get("updated_at") or mapping.get("created_at")),
                reference={"kind": "mapping", "mapping_id": mapping_id, "root_kind": root_kind},
                actions=["open_mapping", "search_files"],
                metadata=redact_sensitive({"mapping_id": mapping_id, "root_kind": root_kind, "enabled": mapping.get("enabled", True)}),
            ))
    return results


def _mapping_file_path(mapping: dict[str, Any], root_kind: str, relative_path: str) -> tuple[Path, Path]:
    if root_kind not in {"source", "target"}:
        raise HTTPException(status_code=422, detail="Invalid mapped root kind")
    root_value = mapping.get(f"{root_kind}_root")
    if not isinstance(root_value, str) or not root_value.strip():
        raise HTTPException(status_code=404, detail="Mapped root is not configured")
    root = Path(root_value).expanduser().resolve(strict=False)
    relative = Path(relative_path)
    if relative.is_absolute() or "\x00" in relative_path:
        raise HTTPException(status_code=400, detail="Invalid mapped relative path")
    candidate = (root / relative).resolve(strict=False)
    if root != candidate and not candidate.is_relative_to(root):
        raise HTTPException(status_code=400, detail="Mapped path escapes its configured root")
    if candidate.is_symlink() or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Mapped file not found")
    return root, candidate


def _mapped_file_records(project_id: str, mappings: list[dict[str, Any]], query: str) -> list[DiscoveryResult]:
    if not query:
        return []
    results: list[DiscoveryResult] = []
    for mapping in mappings:
        if not mapping.get("enabled", True):
            continue
        mapping_id = str(mapping["id"])
        for root_kind in ("source", "target"):
            root_value = mapping.get(f"{root_kind}_root")
            if not isinstance(root_value, str) or not root_value.strip():
                continue
            root = Path(root_value).expanduser().resolve(strict=False)
            if not root.is_dir():
                continue
            for directory, directories, filenames in os.walk(root, followlinks=False):
                directory_path = Path(directory)
                directories[:] = [name for name in directories if not (directory_path / name).is_symlink()]
                for filename in filenames:
                    if len(results) >= MAX_MAPPED_FILE_RESULTS:
                        return results
                    path = directory_path / filename
                    if path.is_symlink() or not path.is_file() or path.suffix.lower() not in _SEARCHABLE_EXTENSIONS:
                        continue
                    relative = path.relative_to(root).as_posix()
                    if not _query_matches(query, filename, relative, mapping.get("name")):
                        continue
                    stat = path.stat()
                    reference_id = f"file:{mapping_id}:{root_kind}:{relative}"
                    actions = ["open", "copy_reference"]
                    if path.suffix.lower() == ".json":
                        actions.append("import_template")
                    results.append(DiscoveryResult(
                        id=reference_id,
                        kind="file",
                        title=filename,
                        subtitle=f"{mapping.get('name', mapping_id)} · {root_kind} · {relative}",
                        project_id=project_id,
                        path=str(path),
                        size_bytes=stat.st_size,
                        updated_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
                        reference={
                            "kind": "mapped_file",
                            "mapping_id": mapping_id,
                            "root_kind": root_kind,
                            "relative_path": relative,
                        },
                        actions=actions,
                        metadata={"extension": path.suffix.lower(), "mapping_id": mapping_id, "root_kind": root_kind},
                    ))
    return results


def _all_records(project_id: str, query: str) -> list[DiscoveryResult]:
    project_dir = _project_dir(project_id)
    mappings = _load_mappings(project_dir)
    records = [*_asset_records(project_dir), *_world_card_records(project_id), *_template_records(project_id), *_mapping_records(project_id, mappings)]
    records.extend(_mapped_file_records(project_id, mappings, query))
    return [item for item in records if _query_matches(query, item.title, item.subtitle, item.description, item.path, item.id)]


def _with_recent(records: list[DiscoveryResult], recent: list[dict[str, str]]) -> list[DiscoveryResult]:
    by_reference = {item.get("reference_id"): item for item in recent}
    return [item.model_copy(update={"recent_at": by_reference.get(item.id, {}).get("used_at")}) for item in records]


def _resolve_source_asset(project_id: str, reference_id: str) -> tuple[dict[str, Any], str]:
    project_dir = _project_dir(project_id)
    parts = reference_id.split(":")
    if len(parts) < 2 or parts[0] not in {"asset", "world-card"}:
        raise HTTPException(status_code=422, detail="Only project assets and linked world cards can be bound")
    if parts[0] == "asset":
        asset_id = parts[1]
    else:
        card_id = parts[1]
        cards_payload = _read_json(VAULT_DIR / "world_cards.json", [])
        cards = cards_payload.get("cards", []) if isinstance(cards_payload, dict) else cards_payload
        card = next((item for item in cards if isinstance(item, dict) and item.get("id") == card_id), None)
        if not card or not (card.get("scope") == "shared" or card.get("project_id") == project_id or project_id in (card.get("project_ids") or [])):
            raise HTTPException(status_code=404, detail="World card not found")
        asset_id = card.get("linked_asset_id")
        if not asset_id:
            raise HTTPException(status_code=409, detail="World card has no linked project asset")
    assets = _read_json(project_dir / "assets.json", [])
    asset = next((item for item in assets if isinstance(item, dict) and item.get("id") == asset_id), None) if isinstance(assets, list) else None
    if not asset:
        raise HTTPException(status_code=404, detail="Project asset not found")
    return asset, parts[0]


@router.get("/{project_id}", response_model=DiscoveryResponse)
async def discover_project_materials(
    project_id: str,
    q: str = Query(default="", max_length=256),
    kind: str | None = Query(default=None, max_length=64),
    recent_only: bool = Query(default=False),
    limit: int = Query(default=80, ge=1, le=MAX_RESULTS),
):
    records = _with_recent(_all_records(project_id, q.strip()), _load_recent(_project_dir(project_id)))
    if kind:
        records = [item for item in records if item.kind == kind]
    if recent_only:
        records = [item for item in records if item.recent_at]
    records.sort(key=lambda item: (item.recent_at or "", item.updated_at or "", item.title.casefold()), reverse=True)
    return DiscoveryResponse(
        project_id=project_id,
        query=q.strip(),
        kind=kind,
        recent_only=recent_only,
        total=min(len(records), limit),
        results=records[:limit],
    )


@router.post("/{project_id}/recent")
async def mark_discovery_recent(project_id: str, request: DiscoveryRecentRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        entry = _mark_recent(project_dir, request.reference_id, request.kind, request.action)
    return {"status": "recorded", "project_id": project_id, "recent": entry}


@router.post("/{project_id}/references")
async def bind_discovery_reference(project_id: str, request: DiscoveryBindRequest):
    asset, source_kind = _resolve_source_asset(project_id, request.reference_id)
    asset_ref = {
        "asset_id": str(asset["id"]),
        "asset_type": str(asset.get("type") or "asset"),
        "asset_name": str(asset.get("name") or asset["id"]),
        "image_path": asset.get("primary_image"),
        "retention": request.retention,
    }
    async with _vault_write_lock():
        if request.target_type == "scene":
            result = await routes_scenes.add_reference_asset(
                project_id,
                request.target_id,
                SceneAssetRef(**asset_ref),
            )
        else:
            shot = routes_shots._find_shot(project_id, request.target_id)
            if not shot:
                raise HTTPException(status_code=404, detail="Shot not found")
            existing = list(shot.get("assets") or [])
            if not any(item.get("asset_id") == asset_ref["asset_id"] for item in existing if isinstance(item, dict)):
                existing.append(asset_ref)
            result = await routes_shots.update_shot(project_id, request.target_id, {"assets": existing})
        _mark_recent(_project_dir(project_id), request.reference_id, source_kind, f"bind_{request.target_type}")
    return {
        "status": "bound",
        "project_id": project_id,
        "target_type": request.target_type,
        "target_id": request.target_id,
        "reference_id": request.reference_id,
        "asset": {"id": asset["id"], "version": asset.get("version", 1), "name": asset.get("name")},
        "target": result,
    }


@router.post("/{project_id}/templates/import-file")
async def import_discovered_template(project_id: str, request: DiscoveryTemplateImportRequest):
    _project_dir(project_id)
    parts = request.reference_id.split(":", 3)
    if len(parts) != 4 or parts[0] != "file":
        raise HTTPException(status_code=422, detail="Template import requires a mapped JSON file reference")
    mapping_id, root_kind, relative_path = parts[1], parts[2], parts[3]
    mapping = next((item for item in _load_mappings(_project_dir(project_id)) if str(item.get("id")) == mapping_id), None)
    if not mapping:
        raise HTTPException(status_code=404, detail="Sync mapping not found")
    _root, path = _mapping_file_path(mapping, root_kind, relative_path)
    if path.suffix.lower() != ".json":
        raise HTTPException(status_code=415, detail="Only JSON workflow files can be imported")
    if path.stat().st_size > MAX_TEMPLATE_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Workflow JSON exceeds the import size limit")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Mapped workflow file is not valid UTF-8 JSON") from exc

    name = request.name or path.stem
    kind = request.kind
    if isinstance(payload, dict) and payload.get("format") == "ai-movie-studio-template" and isinstance(payload.get("template"), dict):
        package = payload["template"]
        name = request.name or str(package.get("name") or name)
        kind = kind or package.get("kind")
        payload = package.get("payload")
    kind = kind or "workflow"
    result = await routes_workflow_templates.import_template(routes_workflow_templates.TemplateImportRequest(
        name=name,
        kind=kind,
        payload=payload,
        project_id=project_id,
        metadata={"discovery_reference": request.reference_id, "discovery_path": str(path)},
    ))
    async with _vault_write_lock():
        _mark_recent(_project_dir(project_id), request.reference_id, "file", "import_template")
    return {
        "status": "imported",
        "project_id": project_id,
        "source_reference": request.reference_id,
        "created": result.get("created"),
        "summary": result.get("summary"),
        "validation": result.get("validation"),
    }
