"""Pre-submit continuity checks for batch storyboard generation.

The check is deliberately read-only.  The caller sends the effective values
from a generator group, while the route loads the project's shots, scenes and
assets to report actionable problems before a batch can start.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from core.drivers import get_image_driver, get_video_driver
from core.logic.asset_primary_versions import project_primary_image_path
from core.logic.shot_asset_references import shot_asset_reference_image


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

ContinuityKind = Literal["image", "video"]
VideoMode = Literal["t2v", "i2v", "r2v", "ia2v"]
Severity = Literal["error", "warning"]


class ContinuityCheckItem(BaseModel):
    shot_id: str = Field(min_length=1, max_length=128)
    model_id: str = Field(min_length=1, max_length=200)
    prompt: str = Field(default="", max_length=4000)
    prompt_confirmed: bool = False
    width: int = Field(default=1024, ge=256, le=4096)
    height: int = Field(default=1024, ge=256, le=4096)
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    resolution: Literal["native", "fast"] = "native"
    loras: List[Dict[str, Any]] = Field(default_factory=list, max_length=32)
    reference_image_paths: List[str] = Field(default_factory=list, max_length=32)
    mode: VideoMode = "t2v"
    first_frame_path: Optional[str] = None
    last_frame_path: Optional[str] = None
    reference_video_path: Optional[str] = None
    reference_audio_path: Optional[str] = None

    @field_validator(
        "reference_image_paths", "first_frame_path", "last_frame_path",
        "reference_video_path", "reference_audio_path",
    )
    @classmethod
    def reject_nul_paths(cls, value):
        values = value if isinstance(value, list) else [value]
        if any(isinstance(item, str) and "\x00" in item for item in values):
            raise ValueError("reference paths cannot contain a NUL byte")
        return value


class ContinuityCheckRequest(BaseModel):
    kind: ContinuityKind
    items: List[ContinuityCheckItem] = Field(min_length=1, max_length=500)

    @field_validator("items")
    @classmethod
    def unique_shots(cls, value: List[ContinuityCheckItem]) -> List[ContinuityCheckItem]:
        ids = [item.shot_id for item in value]
        if len(set(ids)) != len(ids):
            raise ValueError("continuity checks must contain each shot only once")
        return value


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _load_json_list(path: Path, label: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read {label}: {exc}") from exc
    return payload if isinstance(payload, list) else []


def _load_project(project_dir: Path) -> tuple[list[dict], list[dict], list[dict]]:
    return (
        _load_json_list(project_dir / "shots.json", "shots"),
        _load_json_list(project_dir / "assets.json", "assets"),
        _load_json_list(project_dir / "scenes.json", "scenes"),
    )


def _scene_name(scene: Optional[dict], scene_id: Optional[str]) -> Optional[str]:
    if scene:
        return scene.get("name") or scene.get("title") or scene_id
    return scene_id


def _result(item: ContinuityCheckItem, shot: Optional[dict], scene: Optional[dict]) -> dict:
    return {
        "shot_id": item.shot_id,
        "shot_name": shot.get("name") if shot else item.shot_id,
        "scene_id": shot.get("scene_id") if shot else None,
        "scene_name": _scene_name(scene, shot.get("scene_id") if shot else None),
        "valid": True,
        "issues": [],
    }


def _add_issue(
    result: dict,
    code: str,
    message: str,
    *,
    severity: Severity = "error",
    field: Optional[str] = None,
    asset_id: Optional[str] = None,
    path: Optional[str] = None,
) -> None:
    issue = {
        "code": code,
        "severity": severity,
        "message": message,
        "shot_id": result["shot_id"],
        "shot_name": result["shot_name"],
        "scene_id": result["scene_id"],
        "scene_name": result["scene_name"],
    }
    if field:
        issue["field"] = field
    if asset_id:
        issue["asset_id"] = asset_id
    if path:
        issue["path"] = path
    result["issues"].append(issue)
    if severity == "error":
        result["valid"] = False


def _path_exists(project_id: str, path: Optional[str]) -> bool:
    if not path:
        return False
    parsed = urlparse(path)
    if parsed.scheme in {"http", "https"}:
        # Remote drivers are responsible for validating remote URLs.
        return True
    prefix = f"/assets/{project_id}/"
    if path.startswith(prefix):
        return project_primary_image_path(VAULT_DIR, project_id, path) is not None
    try:
        return Path(path).is_file()
    except (OSError, ValueError):
        return False


def _asset_bindings(shot: dict) -> list[dict]:
    bindings: list[dict] = []
    seen: set[str] = set()
    for field in ("assets", "screenplay_assets"):
        for item in shot.get(field) or []:
            if not isinstance(item, dict):
                continue
            asset_id = item.get("asset_id")
            if asset_id and asset_id not in seen:
                seen.add(asset_id)
                bindings.append(item)
    known = {item.get("asset_id") for item in bindings}
    for field in ("scene_asset_ids", "shot_asset_ids"):
        for asset_id in shot.get(field) or []:
            if asset_id and asset_id not in known:
                bindings.append({"asset_id": asset_id})
                known.add(asset_id)
    return bindings


def _driver(item: ContinuityCheckItem, kind: ContinuityKind):
    return get_image_driver(item.model_id) if kind == "image" else get_video_driver(item.model_id)


def _check_model(result: dict, item: ContinuityCheckItem, kind: ContinuityKind) -> Optional[Any]:
    try:
        driver = _driver(item, kind)
    except Exception as exc:  # Driver discovery must become an actionable preflight issue.
        driver = None
        _add_issue(result, "model_unavailable", f"模型 {item.model_id} 无法加载：{exc}", field="model_id")
    if not driver:
        _add_issue(result, "model_incompatible", f"找不到可用的{kind}模型：{item.model_id}", field="model_id")
        return None

    try:
        info = driver.get_info()
    except Exception as exc:
        _add_issue(result, "model_unavailable", f"模型 {item.model_id} 能力信息读取失败：{exc}", field="model_id")
        return None

    features = set(info.supported_features or [])
    if item.loras and not info.supports_loras:
        _add_issue(result, "model_incompatible", f"模型 {info.display_name} 不支持 LoRA，但当前镜头配置了 {len(item.loras)} 个 LoRA", field="loras")
    if kind == "image":
        if item.reference_image_paths and not ({"image_to_image", "multi_reference"} & features):
            _add_issue(result, "model_incompatible", f"模型 {info.display_name} 未声明图片参考能力", field="reference_image_paths")
        if item.width > info.max_width or item.height > info.max_height:
            _add_issue(result, "dimension_unsupported", f"模型 {info.display_name} 最大尺寸为 {info.max_width}×{info.max_height}", field="width")
    else:
        required_feature = {
            "t2v": "text_to_video",
            "i2v": "image_to_video",
            "r2v": "reference_to_video",
            "ia2v": "image_audio_to_video",
        }[item.mode]
        if required_feature not in features:
            _add_issue(result, "model_incompatible", f"模型 {info.display_name} 未声明 {item.mode} 所需能力 {required_feature}", field="mode")
        if item.duration_seconds > info.max_duration_seconds:
            _add_issue(result, "duration_unsupported", f"模型 {info.display_name} 最长支持 {info.max_duration_seconds:g} 秒，当前为 {item.duration_seconds:g} 秒", field="duration_seconds")
        tiers = set(info.resolution_tiers or [])
        if tiers and item.resolution not in tiers:
            _add_issue(result, "resolution_unsupported", f"模型 {info.display_name} 不支持 {item.resolution} 输出档位", field="resolution")
        if item.reference_image_paths and "reference_to_video" not in features and item.mode != "r2v":
            _add_issue(result, "model_incompatible", f"模型 {info.display_name} 不支持当前模式下的额外图片参考", field="reference_image_paths")
    return info


def _check_assets(
    result: dict,
    item: ContinuityCheckItem,
    shot: dict,
    project_id: str,
    assets_by_id: dict[str, dict],
) -> None:
    paths_by_asset: dict[str, str] = {}
    for binding in _asset_bindings(shot):
        asset_id = binding.get("asset_id")
        if not asset_id:
            _add_issue(result, "missing_asset", "镜头存在没有 asset_id 的资产引用", field="assets")
            continue
        asset = assets_by_id.get(asset_id)
        if not asset:
            _add_issue(result, "missing_asset", f"项目素材库中找不到资产 {binding.get('asset_name') or asset_id}", asset_id=asset_id, field="assets")
            continue
        path = shot_asset_reference_image(binding, asset)
        if not path:
            _add_issue(result, "primary_image_missing", f"资产 {asset.get('name') or asset_id} 没有可用于生成的主图", asset_id=asset_id, field="assets")
            continue
        if not _path_exists(project_id, path):
            _add_issue(result, "primary_image_missing", f"资产 {asset.get('name') or asset_id} 的主图文件不存在：{path}", asset_id=asset_id, path=path, field="assets")
            continue
        previous = paths_by_asset.get(path)
        if previous and previous != asset_id:
            _add_issue(result, "reference_conflict", f"资产 {previous} 与 {asset_id} 解析到了同一张参考图", asset_id=asset_id, path=path, field="assets")
        paths_by_asset[path] = asset_id


def _check_references(
    result: dict,
    item: ContinuityCheckItem,
    project_id: str,
    info: Optional[Any],
    kind: ContinuityKind,
) -> None:
    image_paths = list(item.reference_image_paths)
    slots: list[tuple[str, Optional[str]]] = [("reference_image_paths", path) for path in image_paths]
    if kind == "video":
        slots.extend([
            ("first_frame_path", item.first_frame_path),
            ("last_frame_path", item.last_frame_path),
            ("reference_video_path", item.reference_video_path),
            ("reference_audio_path", item.reference_audio_path),
        ])
    seen: dict[str, str] = {}
    for field, path in slots:
        if not path:
            continue
        previous = seen.get(path)
        if previous:
            _add_issue(result, "reference_conflict", f"参考输入 {path} 同时出现在 {previous} 和 {field}", field=field, path=path)
        seen[path] = field
        if not _path_exists(project_id, path):
            _add_issue(result, "reference_missing", f"参考输入文件不存在：{path}", field=field, path=path)

    if kind == "image":
        if info and len(image_paths) > int(info.max_reference_images or 0):
            _add_issue(result, "reference_limit_exceeded", f"模型最多支持 {info.max_reference_images} 张参考图，当前配置 {len(image_paths)} 张", field="reference_image_paths")
        return

    if item.mode == "t2v" and any((item.first_frame_path, item.last_frame_path, item.reference_video_path, item.reference_audio_path, image_paths)):
        _add_issue(result, "reference_conflict", "文生视频模式不能同时带首帧、尾帧、参考图、参考视频或参考音频", field="mode")
    if item.mode in {"i2v", "ia2v"} and not item.first_frame_path:
        _add_issue(result, "first_frame_missing", f"{item.mode} 模式缺少首帧", field="first_frame_path")
    if item.mode == "r2v" and not (image_paths or item.reference_video_path or item.reference_audio_path):
        _add_issue(result, "reference_missing", "参考生视频模式至少需要一张参考图、参考视频或参考音频", field="reference_image_paths")
    if item.mode == "ia2v" and not item.reference_audio_path:
        _add_issue(result, "reference_missing", "图音生视频模式缺少参考音频", field="reference_audio_path")
    if item.last_frame_path and not item.first_frame_path:
        _add_issue(result, "reference_conflict", "设置尾帧时必须同时设置首帧", field="last_frame_path")
    if info:
        if len(image_paths) > int(info.max_reference_images or 0):
            _add_issue(result, "reference_limit_exceeded", f"模型最多支持 {info.max_reference_images} 张参考图，当前配置 {len(image_paths)} 张", field="reference_image_paths")
        video_count = int(bool(item.reference_video_path))
        if video_count > int(info.max_reference_videos or 0):
            _add_issue(result, "reference_limit_exceeded", f"模型最多支持 {info.max_reference_videos} 个参考视频", field="reference_video_path")
        audio_count = int(bool(item.reference_audio_path))
        if audio_count > int(info.max_reference_audio or 0):
            _add_issue(result, "reference_limit_exceeded", f"模型最多支持 {info.max_reference_audio} 个参考音频", field="reference_audio_path")
        total = len(image_paths) + video_count + audio_count
        if int(info.max_total_references or 0) and total > int(info.max_total_references):
            _add_issue(result, "reference_limit_exceeded", f"模型最多支持 {info.max_total_references} 个参考输入，当前配置 {total} 个", field="reference_image_paths")


@router.post("/{project_id}")
async def check_continuity(project_id: str, request: ContinuityCheckRequest):
    project_dir = _project_dir(project_id)
    shots, assets, scenes = _load_project(project_dir)
    shots_by_id = {shot.get("id"): shot for shot in shots if shot.get("id")}
    assets_by_id = {asset.get("id"): asset for asset in assets if asset.get("id")}
    scenes_by_id = {scene.get("id"): scene for scene in scenes if scene.get("id")}
    results: list[dict] = []

    for item in request.items:
        shot = shots_by_id.get(item.shot_id)
        scene = scenes_by_id.get(shot.get("scene_id")) if shot and shot.get("scene_id") else None
        result = _result(item, shot, scene)
        if not shot:
            _add_issue(result, "shot_missing", f"项目中找不到镜头 {item.shot_id}", field="shot_id")
            results.append(result)
            continue
        if shot.get("hidden"):
            _add_issue(result, "hidden_shot", "隐藏镜头不能加入批量生成", field="shot_id")
        if shot.get("scene_id") and not scene:
            _add_issue(result, "scene_missing", f"镜头引用的场景不存在：{shot.get('scene_id')}", field="scene_id")
        if not item.prompt.strip():
            _add_issue(result, "prompt_missing", "正向提示词为空", field="prompt")
        if not item.prompt_confirmed:
            _add_issue(result, "prompt_unconfirmed", "提示词尚未确认", field="prompt_confirmed")
        _check_assets(result, item, shot, project_id, assets_by_id)
        info = _check_model(result, item, request.kind)
        _check_references(result, item, project_id, info, request.kind)
        results.append(result)

    issues = [issue for result in results for issue in result["issues"]]
    errors = [issue for issue in issues if issue["severity"] == "error"]
    warnings = [issue for issue in issues if issue["severity"] == "warning"]
    return {
        "project_id": project_id,
        "kind": request.kind,
        "valid": not errors,
        "checked_count": len(results),
        "summary": {"errors": len(errors), "warnings": len(warnings)},
        "results": results,
        "issues": issues,
    }
