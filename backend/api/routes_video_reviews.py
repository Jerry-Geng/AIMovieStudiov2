"""Frame-review metadata and source-preserving video retakes.

The browser owns frame-by-frame viewing through a native ``<video>`` element.
This API stores only review markers, compiled retake prompts and provenance;
it does not decode or inspect media while loading a review.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, List, Literal, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).parent.parent / "assets"

MarkerCategory = Literal["motion", "identity", "face", "hands", "background", "lighting", "audio", "other"]


class VideoReviewMarker(BaseModel):
    id: Optional[str] = Field(default=None, max_length=128)
    frame_index: int = Field(ge=0)
    time_seconds: float = Field(ge=0.0, le=86400.0)
    category: MarkerCategory = "other"
    note: str = Field(default="", max_length=2000)
    prompt: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("note", "prompt")
    @classmethod
    def reject_nul_text(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("review text cannot contain a NUL byte")
        return value.strip() if value is not None else None


class VideoReviewSaveRequest(BaseModel):
    review_id: Optional[str] = Field(default=None, max_length=128)
    take_id: str = Field(min_length=1, max_length=128)
    source_path: str = Field(min_length=1, max_length=2048)
    markers: List[VideoReviewMarker] = Field(default_factory=list, max_length=200)
    notes: str = Field(default="", max_length=4000)
    expected_revision: Optional[int] = Field(default=None, ge=1)

    @field_validator("source_path", "notes")
    @classmethod
    def reject_nul_fields(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("review fields cannot contain a NUL byte")
        return value.strip()


class AttachVideoSourceRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=2048)
    name: Optional[str] = Field(default=None, max_length=200)

    @field_validator("source_path", "name")
    @classmethod
    def reject_nul_fields(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and "\x00" in value:
            raise ValueError("source fields cannot contain a NUL byte")
        return value.strip() if value is not None else None


class RetakePromptRequest(BaseModel):
    review_id: str = Field(min_length=1, max_length=128)
    instruction: str = Field(default="", max_length=4000)

    @field_validator("instruction")
    @classmethod
    def clean_instruction(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("instruction cannot contain a NUL byte")
        return value.strip()


class RetakeCommitRequest(BaseModel):
    review_id: str = Field(min_length=1, max_length=128)
    take_id: str = Field(min_length=1, max_length=128)
    replace_timeline: bool = True


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _reviews_path(project_id: str) -> Path:
    return _project_dir(project_id) / "video_reviews.json"


def _shots_path(project_id: str) -> Path:
    return _project_dir(project_id) / "shots.json"


def _load_shots(project_id: str) -> list[dict]:
    path = _shots_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read shots: {exc}") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=500, detail="shots must contain a list")
    return [item for item in payload if isinstance(item, dict)]


def _save_shots(project_id: str, shots: list[dict]) -> None:
    path = _shots_path(project_id)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(shots, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temp.replace(path)


def _load_reviews(project_id: str) -> list[dict]:
    path = _reviews_path(project_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read video reviews: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("reviews"), list):
        payload = payload["reviews"]
    return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []


def _save_reviews(project_id: str, reviews: list[dict]) -> None:
    path = _reviews_path(project_id)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"version": 1, "reviews": reviews}, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def _find_shot(shots: list[dict], shot_id: str) -> Optional[dict]:
    return next((shot for shot in shots if shot.get("id") == shot_id), None)


def _find_review(reviews: list[dict], review_id: str) -> Optional[dict]:
    return next((review for review in reviews if review.get("id") == review_id), None)


def _public_review(review: dict) -> dict:
    return dict(review)


def _take_summary(take: dict) -> dict:
    return {
        "id": take.get("id"),
        "path": take.get("path"),
        "selected": bool(take.get("selected")),
        "model_id": take.get("model_id"),
        "prompt": take.get("prompt"),
        "created_at": take.get("created_at"),
        "retake_of": take.get("retake_of"),
        "retake_range": take.get("retake_range"),
        "review_id": take.get("video_review_id"),
    }


def _safe_source_path(project_id: str, source_path: str, require_file: bool = False) -> str:
    parsed = urlparse(source_path)
    if parsed.scheme in {"http", "https"}:
        return source_path
    prefix = f"/assets/{project_id}/"
    if not source_path.startswith(prefix) or ".." in Path(source_path).parts:
        raise HTTPException(status_code=422, detail="Video source must be inside the project assets")
    local = (VAULT_DIR / source_path[len("/assets/"):]).resolve()
    project_root = (VAULT_DIR / project_id).resolve()
    if project_root not in local.parents:
        raise HTTPException(status_code=422, detail="Video source must be inside the project assets")
    if require_file and not local.is_file():
        raise HTTPException(status_code=404, detail="Video source file not found")
    return source_path


def _shot_take(shot: dict, take_id: str) -> Optional[dict]:
    return next((take for take in shot.get("video_takes", []) if take.get("id") == take_id), None)


def _require_review(project_id: str, shot_id: str, review_id: str) -> tuple[dict, list[dict], dict]:
    shot = _find_shot(_load_shots(project_id), shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    reviews = _load_reviews(project_id)
    review = _find_review(reviews, review_id)
    if not review or review.get("shot_id") != shot_id:
        raise HTTPException(status_code=404, detail="Video review not found")
    return shot, reviews, review


@router.get("/{project_id}/{shot_id}")
async def get_video_review(project_id: str, shot_id: str):
    _project_dir(project_id)
    shot = _find_shot(_load_shots(project_id), shot_id)
    if not shot:
        raise HTTPException(status_code=404, detail="Shot not found")
    takes = [_take_summary(take) for take in shot.get("video_takes", []) if take.get("path")]
    reviews = [
        _public_review(review)
        for review in _load_reviews(project_id)
        if review.get("shot_id") == shot_id
    ]
    return {
        "project_id": project_id,
        "shot_id": shot_id,
        "shot_name": shot.get("name"),
        "current_video_path": shot.get("video_clip_path"),
        "selected_take_id": next((take.get("id") for take in shot.get("video_takes", []) if take.get("selected")), None),
        "takes": takes,
        "reviews": reviews,
    }


@router.post("/{project_id}/{shot_id}/source")
async def attach_video_source(project_id: str, shot_id: str, request: AttachVideoSourceRequest):
    _project_dir(project_id)
    _safe_source_path(project_id, request.source_path, require_file=True)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        existing = next((take for take in shot.get("video_takes", []) if take.get("path") == request.source_path), None)
        if existing:
            take_id = existing.get("id")
        else:
            for take in shot.get("video_takes", []):
                take["selected"] = False
            take_id = f"uploaded_{uuid.uuid4().hex[:10]}"
            shot.setdefault("video_takes", []).append({
                "id": take_id,
                "path": request.source_path,
                "seed": None,
                "prompt": "",
                "negative_prompt": None,
                "model_id": "uploaded",
                "mode": "i2v",
                "created_at": datetime.utcnow().isoformat(),
                "selected": True,
                "source_type": "uploaded",
                "name": request.name,
            })
        for take in shot.get("video_takes", []):
            take["selected"] = take.get("id") == take_id
        shot["video_clip_path"] = request.source_path
        shot["status"] = "video_generated"
        shot["updated_at"] = datetime.utcnow().isoformat()
        _save_shots(project_id, shots)
    return {"status": "attached", "take_id": take_id, "path": request.source_path}


@router.post("/{project_id}/{shot_id}/reviews")
async def save_video_review(project_id: str, shot_id: str, request: VideoReviewSaveRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        take = _shot_take(shot, request.take_id)
        if not take:
            raise HTTPException(status_code=404, detail="Take not found")
        source_path = _safe_source_path(project_id, request.source_path)
        if take.get("path") != source_path:
            raise HTTPException(status_code=409, detail="Review source does not match the selected take")
        reviews = _load_reviews(project_id)
        now = datetime.utcnow().isoformat()
        review = _find_review(reviews, request.review_id) if request.review_id else None
        if review:
            if review.get("shot_id") != shot_id or review.get("take_id") != request.take_id:
                raise HTTPException(status_code=409, detail="Review source changed in another session")
            if request.expected_revision is not None and request.expected_revision != int(review.get("revision", 1)):
                raise HTTPException(status_code=409, detail="Video review changed in another session")
            revision = int(review.get("revision", 1)) + 1
        else:
            review = {
                "id": request.review_id or f"video_review_{uuid.uuid4().hex[:10]}",
                "project_id": project_id,
                "shot_id": shot_id,
                "take_id": request.take_id,
                "source_path": source_path,
                "created_at": now,
                "retake_history": [],
            }
            revision = 1
            reviews.append(review)
        review.update({
            "source_path": source_path,
            "markers": [
                {**marker.model_dump(), "id": marker.id or f"marker_{uuid.uuid4().hex[:10]}"}
                for marker in request.markers
            ],
            "notes": request.notes,
            "revision": revision,
            "status": "open",
            "retake_prompt": None,
            "updated_at": now,
        })
        _save_reviews(project_id, reviews)
    return _public_review(review)


@router.post("/{project_id}/{shot_id}/prompt")
async def build_video_retake_prompt(project_id: str, shot_id: str, request: RetakePromptRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        shot, reviews, review = _require_review(project_id, shot_id, request.review_id)
        markers = sorted(review.get("markers", []), key=lambda marker: (marker.get("time_seconds", 0), marker.get("frame_index", 0)))
        details = []
        for marker in markers:
            detail = marker.get("prompt") or marker.get("note")
            if detail:
                details.append(f"at {float(marker.get('time_seconds', 0)):.2f}s ({marker.get('category', 'other')}): {detail}")
        if not details and not request.instruction:
            raise HTTPException(status_code=422, detail="Add a marker note or retake instruction first")
        take = _shot_take(shot, review.get("take_id")) or {}
        base = (take.get("prompt") or "Preserve the original shot, camera, subject identity, lighting and timing").strip()
        corrections = "; ".join(details) if details else request.instruction
        prompt = f"{base}. Retake only the marked segment and correct these issues: {corrections}. Keep the start and end frames continuous with the original clip."
        if request.instruction and details:
            prompt += f" Additional direction: {request.instruction}."
        review["retake_prompt"] = prompt
        review["revision"] = int(review.get("revision", 1)) + 1
        review["updated_at"] = datetime.utcnow().isoformat()
        _save_reviews(project_id, reviews)
    return {"review_id": review["id"], "revision": review["revision"], "prompt": prompt}


def _load_timeline(project_id: str) -> tuple[Path, dict]:
    path = _project_dir(project_id) / "timeline.json"
    if not path.exists():
        return path, {"projectId": project_id, "fps": 24, "videoTracks": [], "audioTracks": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read timeline: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail="Timeline must contain an object")
    return path, payload


def _save_timeline(path: Path, timeline: dict) -> None:
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(timeline, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


@router.post("/{project_id}/{shot_id}/commit-retake")
async def commit_video_review_retake(project_id: str, shot_id: str, request: RetakeCommitRequest):
    _project_dir(project_id)
    async with _vault_write_lock():
        shots = _load_shots(project_id)
        shot = _find_shot(shots, shot_id)
        if not shot:
            raise HTTPException(status_code=404, detail="Shot not found")
        reviews = _load_reviews(project_id)
        review = _find_review(reviews, request.review_id)
        if not review or review.get("shot_id") != shot_id:
            raise HTTPException(status_code=404, detail="Video review not found")
        if request.take_id == review.get("take_id"):
            raise HTTPException(status_code=422, detail="Replacement take must differ from the reviewed source take")
        replacement = _shot_take(shot, request.take_id)
        if not replacement:
            raise HTTPException(status_code=404, detail="Replacement take not found")
        source_path = review.get("source_path")
        replacement_path = replacement.get("path")
        if not source_path or not replacement_path:
            raise HTTPException(status_code=422, detail="Review and replacement take must have source paths")

        updated_clip_ids: list[str] = []
        preserved_clip_fields: dict[str, dict[str, Any]] = {}
        timeline_path = _project_dir(project_id) / "timeline.json"
        if request.replace_timeline and timeline_path.exists():
            _, timeline = _load_timeline(project_id)
            source_ids = {shot_id, f"{shot_id}_{review.get('take_id')}"}
            for track in timeline.get("videoTracks", []) + timeline.get("audioTracks", []):
                for clip in track.get("clips", []) if isinstance(track, dict) else []:
                    if not isinstance(clip, dict) or clip.get("followShotTake") is False:
                        continue
                    belongs = clip.get("sourceId") in source_ids or clip.get("sourceUrl") == source_path
                    if not belongs:
                        continue
                    clip_id = str(clip.get("id") or "")
                    preserved_clip_fields[clip_id] = {
                        "startTime": clip.get("startTime"),
                        "trimInSeconds": clip.get("trimInSeconds"),
                        "trimOutSeconds": clip.get("trimOutSeconds"),
                        "groupId": clip.get("groupId"),
                    }
                    clip["sourceUrl"] = replacement_path
                    clip["sourceId"] = f"{shot_id}_{request.take_id}"
                    updated_clip_ids.append(clip_id)
            _save_timeline(timeline_path, timeline)

        now = datetime.utcnow().isoformat()
        replacement["video_review_id"] = review["id"]
        replacement["retake_source_take_id"] = review.get("take_id")
        replacement["retake_prompt"] = review.get("retake_prompt")
        shot["updated_at"] = now
        _save_shots(project_id, shots)
        history = review.setdefault("retake_history", [])
        history.append({
            "take_id": request.take_id,
            "source_take_id": review.get("take_id"),
            "source_path": source_path,
            "replacement_path": replacement_path,
            "retake_range": replacement.get("retake_range"),
            "timeline_clip_ids": updated_clip_ids,
            "committed_at": now,
        })
        review["status"] = "retake_committed"
        review["revision"] = int(review.get("revision", 1)) + 1
        review["updated_at"] = now
        _save_reviews(project_id, reviews)

    return {
        "status": "committed",
        "review": _public_review(review),
        "replacement_take_id": request.take_id,
        "timeline": {
            "updated_clip_ids": updated_clip_ids,
            "preserved_clip_fields": preserved_clip_fields,
        },
        "source_relation": {
            "source_take_id": review.get("take_id"),
            "replacement_take_id": request.take_id,
            "source_path": source_path,
            "replacement_path": replacement_path,
            "retake_range": replacement.get("retake_range"),
        },
    }
