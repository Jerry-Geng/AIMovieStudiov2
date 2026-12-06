"""Project-local source text library for novels and other written material.

Source text is deliberately kept separate from screenplay and media assets. The
list endpoint returns metadata only; a caller must explicitly request content
for a source or chapter. No image, video, or audio file is opened here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from api.routes_shots import _vault_write_lock


router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
MAX_SOURCE_BYTES = 16 * 1024 * 1024
ALLOWED_EXTENSIONS = {".txt", ".md", ".fountain"}
_CHAPTER_RE = re.compile(
    r"(?im)^[ \t]*(?:序章|楔子|引子|前言|第[0-9０-９一二三四五六七八九十百千万两零〇]+[章节回卷].*|chapter\s+.+|part\s+.+)[ \t]*$"
)


class SourceTextCreateRequest(BaseModel):
    title: str = Field(default="", max_length=300)
    text: str = Field(min_length=1, max_length=16 * 1024 * 1024)
    filename: str = Field(default="", max_length=512)
    allow_duplicate: bool = False


class SourceTextDeleteRequest(BaseModel):
    expected_updated_at: Optional[str] = Field(default=None, max_length=128)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id or "\x00" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    root = VAULT_DIR.resolve()
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != root or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


def _index_path(project_dir: Path) -> Path:
    return project_dir / "source_texts.json"


def _source_dir(project_dir: Path) -> Path:
    return project_dir / "source_texts"


def _read_index(project_dir: Path) -> list[dict[str, Any]]:
    path = _index_path(project_dir)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read source text index: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
        return []
    return [item for item in payload["sources"] if isinstance(item, dict) and item.get("source_id")]


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_index(project_dir: Path, records: list[dict[str, Any]]) -> None:
    payload = json.dumps({"version": 1, "sources": records}, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(_index_path(project_dir), payload)


def _normalize_text(text: str) -> str:
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        raise HTTPException(status_code=422, detail="Source text is empty")
    encoded_size = len(normalized.encode("utf-8"))
    if encoded_size > MAX_SOURCE_BYTES:
        raise HTTPException(status_code=413, detail=f"Source text exceeds {MAX_SOURCE_BYTES} bytes")
    return normalized


def _chapter_records(text: str) -> list[dict[str, Any]]:
    matches = list(_CHAPTER_RE.finditer(text))
    spans: list[tuple[str, int, int]] = []
    if matches and text[:matches[0].start()].strip():
        spans.append(("前言", 0, matches[0].start()))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        spans.append((match.group(0).strip(), match.start(), end))
    if not spans:
        spans = [("全文", 0, len(text))]

    chapters = []
    for index, (title, start, end) in enumerate(spans, start=1):
        content = text[start:end].strip()
        chapters.append({
            "chapter_id": f"chapter-{index:03d}",
            "index": index,
            "title": title[:300],
            "start_char": start,
            "end_char": end,
            "char_count": len(content),
        })
    return chapters


def _format_from_filename(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return suffix.lstrip(".") if suffix else "text"


def _public_record(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key != "storage_path"}


def _find_source(project_dir: Path, source_id: str) -> dict[str, Any]:
    record = next((item for item in _read_index(project_dir) if item.get("source_id") == source_id), None)
    if not record:
        raise HTTPException(status_code=404, detail="Source text not found")
    return record


def _source_path(project_dir: Path, record: dict[str, Any]) -> Path:
    source_id = str(record.get("source_id", ""))
    if not re.fullmatch(r"source-[a-f0-9]{16,64}", source_id):
        raise HTTPException(status_code=500, detail="Invalid source text storage id")
    path = (_source_dir(project_dir) / f"{source_id}.txt").resolve()
    if path.parent != _source_dir(project_dir).resolve():
        raise HTTPException(status_code=500, detail="Invalid source text storage path")
    return path


def _create_record(project_dir: Path, text: str, title: str, filename: str, allow_duplicate: bool) -> dict[str, Any]:
    normalized = _normalize_text(text)
    source_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    records = _read_index(project_dir)
    existing = next((item for item in records if item.get("sha256") == source_hash), None)
    if existing and not allow_duplicate:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "source_text_duplicate",
                "message": "An identical source text already exists",
                "source_id": existing.get("source_id"),
            },
        )

    source_id = f"source-{uuid.uuid4().hex[:24]}"
    now = _now()
    chapters = _chapter_records(normalized)
    record = {
        "source_id": source_id,
        "title": (title.strip() or Path(filename).stem or "未命名原文")[:300],
        "filename": filename.strip()[:512],
        "format": _format_from_filename(filename),
        "sha256": source_hash,
        "byte_count": len(normalized.encode("utf-8")),
        "char_count": len(normalized),
        "chapter_count": len(chapters),
        "chapters": chapters,
        "created_at": now,
        "updated_at": now,
        "storage_path": f"source_texts/{source_id}.txt",
    }
    _atomic_write_text(_source_dir(project_dir) / f"{source_id}.txt", normalized)
    _write_index(project_dir, [*records, record])
    return record


@router.get("/{project_id}")
async def list_source_texts(project_id: str):
    project_dir = _project_dir(project_id)
    records = [_public_record(item) for item in _read_index(project_dir)]
    records.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
    return {"project_id": project_id, "sources": records}


@router.post("/{project_id}", status_code=201)
async def create_source_text(project_id: str, request: SourceTextCreateRequest):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        record = _create_record(project_dir, request.text, request.title, request.filename, request.allow_duplicate)
    return {"project_id": project_id, "source": _public_record(record)}


@router.post("/{project_id}/upload", status_code=201)
async def upload_source_text(
    project_id: str,
    file: UploadFile = File(...),
    title: str = Form(default=""),
    allow_duplicate: bool = Form(default=False),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No source text file provided")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Source text must be .txt, .md, or .fountain")
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_SOURCE_BYTES:
            raise HTTPException(status_code=413, detail=f"Source text exceeds {MAX_SOURCE_BYTES} bytes")
        chunks.append(chunk)
    text = b"".join(chunks).decode("utf-8", errors="replace")
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        record = _create_record(project_dir, text, title, file.filename, allow_duplicate)
    return {"project_id": project_id, "source": _public_record(record)}


@router.get("/{project_id}/{source_id}")
async def get_source_text(project_id: str, source_id: str):
    project_dir = _project_dir(project_id)
    return {"project_id": project_id, "source": _public_record(_find_source(project_dir, source_id))}


@router.get("/{project_id}/{source_id}/content")
async def get_source_text_content(project_id: str, source_id: str, chapter_id: Optional[str] = None):
    project_dir = _project_dir(project_id)
    record = _find_source(project_dir, source_id)
    path = _source_path(project_dir, record)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not read source text: {exc}") from exc

    chapter = None
    if chapter_id:
        chapter = next((item for item in record.get("chapters", []) if item.get("chapter_id") == chapter_id), None)
        if chapter is None:
            raise HTTPException(status_code=404, detail="Source text chapter not found")
        text = text[int(chapter["start_char"]):int(chapter["end_char"])].strip()
    return {
        "project_id": project_id,
        "source": _public_record(record),
        "chapter": chapter,
        "text": text,
        "char_count": len(text),
    }


@router.delete("/{project_id}/{source_id}")
async def delete_source_text(project_id: str, source_id: str, body: Optional[SourceTextDeleteRequest] = None):
    project_dir = _project_dir(project_id)
    async with _vault_write_lock():
        records = _read_index(project_dir)
        record = next((item for item in records if item.get("source_id") == source_id), None)
        if not record:
            raise HTTPException(status_code=404, detail="Source text not found")
        if body and body.expected_updated_at and body.expected_updated_at != record.get("updated_at"):
            raise HTTPException(status_code=409, detail="Source text changed; reload before deleting")
        _source_path(project_dir, record).unlink(missing_ok=True)
        _write_index(project_dir, [item for item in records if item.get("source_id") != source_id])
    return {"status": "deleted", "project_id": project_id, "source_id": source_id}
