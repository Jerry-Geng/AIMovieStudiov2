"""Project canvas layout persistence."""

import asyncio
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from core.logic.job_ledger import list_jobs, read_job, upsert_job
from core.schemas.production_graph import (
    ProductionGraph,
    ProductionMediaReference,
    ProductionNode,
    ProductionRun,
    migrate_production_graph,
)

router = APIRouter()
VAULT_DIR = Path(__file__).resolve().parent.parent / "assets"
_NODE_RUN_TASKS: dict[str, asyncio.Task] = {}
_NODE_RUN_LOCKS: dict[str, asyncio.Lock] = {}
_ACTIVE_RUN_STATUSES = {"queued", "running", "paused"}
_TERMINAL_RUN_STATUSES = {"succeeded", "failed", "cancelled", "skipped"}


class CanvasPosition(BaseModel):
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)


class CanvasNote(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(default="", max_length=10_000)


class CanvasManualEdge(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)


class CanvasViewport(BaseModel):
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    zoom: float = Field(gt=0, le=10)


class CanvasGroup(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=256)
    node_ids: List[str] = Field(default_factory=list, max_length=2_000)
    collapsed: bool = False


class CanvasState(BaseModel):
    graph: ProductionGraph = Field(default_factory=ProductionGraph)
    positions: Dict[str, CanvasPosition] = Field(default_factory=dict)
    notes: List[CanvasNote] = Field(default_factory=list, max_length=500)
    edges: List[CanvasManualEdge] = Field(default_factory=list, max_length=2_000)
    groups: List[CanvasGroup] = Field(default_factory=list, max_length=500)
    viewport: CanvasViewport = Field(
        default_factory=lambda: CanvasViewport(x=0, y=0, zoom=1)
    )


class NodeRunRequest(BaseModel):
    scope: Literal["single", "downstream"] = "single"
    input_snapshot: Dict[str, Any] = Field(default_factory=dict)
    input_references: List[str] = Field(default_factory=list, max_length=128)


class MediaReferenceRequest(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=128)
    kind: Literal["asset", "shot", "image", "video", "audio", "take", "timeline_clip", "node_output"]
    source_id: str = Field(min_length=1, max_length=128)
    version_id: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=4_096)
    snapshot: Dict[str, Any] = Field(default_factory=dict)


class NodeRunResponse(BaseModel):
    runs: List[ProductionRun]
    jobs: List[Dict[str, Any]]


def _project_dir(project_id: str) -> Path:
    if not project_id or project_id in {".", ".."} or "/" in project_id or "\\" in project_id:
        raise HTTPException(status_code=400, detail="Invalid project id")
    project_dir = (VAULT_DIR / project_id).resolve()
    if project_dir.parent != VAULT_DIR.resolve() or not project_dir.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return project_dir


@router.get("/{project_id}", response_model=CanvasState)
async def get_canvas_state(project_id: str):
    project_dir = _project_dir(project_id)
    state_file = project_dir / "canvas.json"
    if not state_file.exists():
        return CanvasState()
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
        payload["graph"] = migrate_production_graph(payload.get("graph")).model_dump(mode="json")
        return CanvasState.model_validate(payload)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail="Canvas state is invalid") from exc


@router.put("/{project_id}", response_model=CanvasState)
async def save_canvas_state(project_id: str, state: CanvasState):
    project_dir = _project_dir(project_id)
    state_file = project_dir / "canvas.json"
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=project_dir,
            prefix=".canvas-",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(state.model_dump_json(indent=2))
            temporary_file.write("\n")
        os.replace(temporary_path, state_file)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save canvas state") from exc
    return state


@router.get("/{project_id}/media-references", response_model=List[ProductionMediaReference])
async def list_media_references(project_id: str):
    state = await get_canvas_state(project_id)
    return state.graph.media_references


@router.post("/{project_id}/media-references", response_model=ProductionMediaReference, status_code=201)
async def register_media_reference(project_id: str, request: MediaReferenceRequest):
    _project_dir(project_id)
    async with _node_run_lock(project_id):
        state = await get_canvas_state(project_id)
        if request.id:
            same_id = next((item for item in state.graph.media_references if item.id == request.id), None)
            if same_id:
                if any(same_id.model_dump(mode="json")[key] != value for key, value in request.model_dump(mode="json", exclude_none=True).items()):
                    raise HTTPException(status_code=409, detail="Media reference id already exists with different content")
                return same_id
        existing = next((item for item in state.graph.media_references if (
            item.kind == request.kind
            and item.source_id == request.source_id
            and item.version_id == request.version_id
            and item.url == request.url
        )), None)
        if existing:
            return existing
        reference = ProductionMediaReference(
            id=request.id or f"media-{uuid.uuid4().hex}",
            kind=request.kind,
            source_id=request.source_id,
            version_id=request.version_id,
            url=request.url,
            snapshot=request.snapshot,
            created_at=_utc_now(),
        )
        state.graph = state.graph.model_copy(update={
            "media_references": [*state.graph.media_references, reference],
        })
        await save_canvas_state(project_id, state)
        return reference


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _duration_ms(started_at: str, finished_at: str) -> int | None:
    if not started_at or not finished_at:
        return None
    try:
        started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        finished = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0, int((finished - started).total_seconds() * 1000))


def _node_run_lock(project_id: str) -> asyncio.Lock:
    return _NODE_RUN_LOCKS.setdefault(project_id, asyncio.Lock())


def _find_node(state: CanvasState, node_id: str) -> ProductionNode:
    node = next((item for item in state.graph.nodes if item.id == node_id), None)
    if node is None:
        raise HTTPException(status_code=404, detail="Production node not found")
    return node


def _find_run(state: CanvasState, run_id: str) -> ProductionRun:
    run = next((item for item in state.graph.runs if item.id == run_id), None)
    if run is None:
        raise HTTPException(status_code=404, detail="Production node run not found")
    return run


def _replace_run(state: CanvasState, updated: ProductionRun) -> None:
    state.graph = state.graph.model_copy(update={
        "runs": [updated if run.id == updated.id else run for run in state.graph.runs],
    })


def _job_for_run(project_id: str, node: ProductionNode, run: ProductionRun) -> dict[str, Any]:
    return upsert_job(
        "production_node",
        run.id,
        project_id=project_id,
        status=run.status,
        request_snapshot=run.input_snapshot,
        state={
            "run_id": run.id,
            "node_id": run.node_id,
            "node_kind": node.kind,
            "progress": run.progress,
            "attempt": run.attempt,
        },
        result_snapshot={
            "input_references": run.input_references,
            "output_references": run.output_references,
        },
        error=run.error,
        clear_error=run.error is None,
        metadata={"node_id": node.id, "node_kind": node.kind, "attempt": run.attempt},
    )


async def _persist_run_update(
    project_id: str,
    run_id: str,
    *,
    media_reference: ProductionMediaReference | None = None,
    **updates: Any,
) -> tuple[ProductionRun, dict[str, Any]]:
    async with _node_run_lock(project_id):
        state = await get_canvas_state(project_id)
        current = _find_run(state, run_id)
        node = _find_node(state, current.node_id)
        now = _utc_now()
        next_status = updates.get("status", current.status)
        if next_status in _TERMINAL_RUN_STATUSES and "duration_ms" not in updates:
            updates["duration_ms"] = _duration_ms(current.created_at, now)
        updated = current.model_copy(update={**updates, "updated_at": now})
        _replace_run(state, updated)
        if media_reference is not None:
            existing = [item for item in state.graph.media_references if item.id != media_reference.id]
            state.graph = state.graph.model_copy(update={
                "media_references": [*existing, media_reference],
            })
        await save_canvas_state(project_id, state)
        return updated, _job_for_run(project_id, node, updated)


def _downstream_node_ids(graph: ProductionGraph, node_id: str) -> list[str]:
    result: list[str] = []
    seen = {node_id}
    pending = [node_id]
    while pending:
        current = pending.pop(0)
        for connection in graph.connections:
            if connection.source_node_id != current or connection.target_node_id in seen:
                continue
            seen.add(connection.target_node_id)
            result.append(connection.target_node_id)
            pending.append(connection.target_node_id)
    return result


def _start_node_task(project_id: str, run_id: str) -> None:
    current = _NODE_RUN_TASKS.get(run_id)
    if current and not current.done():
        return
    task = asyncio.create_task(_run_node_worker(project_id, run_id), name=f"production-node-{run_id}")
    _NODE_RUN_TASKS[run_id] = task

    def _on_done(completed: asyncio.Task) -> None:
        if _NODE_RUN_TASKS.get(run_id) is completed:
            _NODE_RUN_TASKS.pop(run_id, None)
        if completed.cancelled():
            return
        error = completed.exception()
        if error:
            print(f"[production-node] worker failed ({project_id}/{run_id}): {type(error).__name__}: {error}")

    task.add_done_callback(_on_done)


def _cancel_node_task(run_id: str) -> None:
    task = _NODE_RUN_TASKS.get(run_id)
    if task and not task.done():
        task.cancel()


async def _run_node_worker(project_id: str, run_id: str) -> None:
    try:
        run, _ = await _persist_run_update(project_id, run_id, status="running", progress=5, error=None)
        state = await get_canvas_state(project_id)
        node = _find_node(state, run.node_id)
        duration = node.config.get("control_duration_ms", 240)
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            duration = 240
        duration = min(5000, max(50, int(duration)))
        for progress in (25, 50, 75):
            await asyncio.sleep(duration / 4000)
            current_state = await get_canvas_state(project_id)
            current = _find_run(current_state, run_id)
            if current.status != "running":
                return
            run, _ = await _persist_run_update(project_id, run_id, status="running", progress=progress, error=None)
        if node.config.get("simulate_failure") is True:
            await _persist_run_update(
                project_id,
                run_id,
                status="failed",
                progress=100,
                error="节点配置要求本次运行失败",
            )
            return
        output_reference = f"node-run://{project_id}/{node.id}/{run_id}"
        media_reference = ProductionMediaReference(
            id=output_reference,
            kind="node_output",
            source_id=node.id,
            version_id=f"{run_id}:attempt-{run.attempt}",
            url=output_reference,
            snapshot={
                "run_id": run_id,
                "attempt": run.attempt,
                "node": node.model_dump(mode="json"),
                "input_snapshot": run.input_snapshot,
                "input_references": run.input_references,
            },
            created_at=_utc_now(),
        )
        await _persist_run_update(
            project_id,
            run_id,
            status="succeeded",
            progress=100,
            output_references=[output_reference],
            error=None,
            media_reference=media_reference,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        try:
            await _persist_run_update(project_id, run_id, status="failed", progress=100, error=str(exc)[:10_000])
        except Exception as persist_error:
            print(f"[production-node] could not persist failure ({project_id}/{run_id}): {persist_error}")


async def _recover_orphan_runs(project_id: str, state: CanvasState) -> CanvasState:
    recovered: list[tuple[ProductionRun, ProductionNode]] = []
    for run in state.graph.runs:
        if run.status not in {"queued", "running"} or run.id in _NODE_RUN_TASKS:
            continue
        node = next((item for item in state.graph.nodes if item.id == run.node_id), None)
        if node is None:
            continue
        updated = run.model_copy(update={
            "status": "paused",
            "error": "服务重启后已暂停，请继续运行",
            "updated_at": _utc_now(),
        })
        _replace_run(state, updated)
        recovered.append((updated, node))
    if recovered:
        await save_canvas_state(project_id, state)
        for run, node in recovered:
            _job_for_run(project_id, node, run)
    return state


@router.get("/{project_id}/runs", response_model=NodeRunResponse)
async def list_node_runs(project_id: str):
    state = await get_canvas_state(project_id)
    state = await _recover_orphan_runs(project_id, state)
    return NodeRunResponse(
        runs=state.graph.runs,
        jobs=list_jobs(project_id=project_id, job_types=["production_node"]),
    )


@router.post("/{project_id}/nodes/{node_id}/run", response_model=NodeRunResponse, status_code=202)
async def run_production_node(project_id: str, node_id: str, request: NodeRunRequest):
    _project_dir(project_id)
    async with _node_run_lock(project_id):
        state = await get_canvas_state(project_id)
        source_node = _find_node(state, node_id)
        known_reference_ids = {reference.id for reference in state.graph.media_references}
        unknown_references = [reference_id for reference_id in request.input_references if reference_id not in known_reference_ids]
        if unknown_references:
            raise HTTPException(status_code=422, detail=f"Unknown media reference: {unknown_references[0]}")
        target_ids = [node_id, *_downstream_node_ids(state.graph, node_id)] if request.scope == "downstream" else [node_id]
        for target_id in target_ids:
            if any(run.node_id == target_id and run.status in _ACTIVE_RUN_STATUSES for run in state.graph.runs):
                raise HTTPException(status_code=409, detail=f"Node already has an active run: {target_id}")
        now = _utc_now()
        new_runs = []
        for target_id in target_ids:
            target_node = _find_node(state, target_id)
            snapshot = {
                "node": target_node.model_dump(mode="json"),
                "provided": request.input_snapshot,
                "input_references": list(request.input_references),
                "scope": request.scope,
                "triggered_by": source_node.id,
            }
            new_runs.append(ProductionRun(
                id=f"run-{uuid.uuid4().hex}",
                node_id=target_id,
                status="queued",
                input_snapshot=snapshot,
                created_at=now,
                updated_at=now,
                attempt=1,
                progress=0,
                input_references=list(request.input_references),
            ))
        state.graph = state.graph.model_copy(update={"runs": [*state.graph.runs, *new_runs]})
        await save_canvas_state(project_id, state)
        jobs = [_job_for_run(project_id, _find_node(state, run.node_id), run) for run in new_runs]
    for run in new_runs:
        _start_node_task(project_id, run.id)
    return NodeRunResponse(runs=new_runs, jobs=jobs)


@router.post("/{project_id}/runs/{run_id}/{action}", response_model=NodeRunResponse)
async def control_production_node_run(project_id: str, run_id: str, action: str):
    if action not in {"pause", "resume", "stop", "retry", "skip"}:
        raise HTTPException(status_code=404, detail="Unknown production node run action")
    _project_dir(project_id)
    start_again = False
    start_run_id = run_id
    cancel = False
    retry_run: ProductionRun | None = None
    retry_job: dict[str, Any] | None = None
    async with _node_run_lock(project_id):
        state = await get_canvas_state(project_id)
        current = _find_run(state, run_id)
        node = _find_node(state, current.node_id)
        updates: dict[str, Any]
        if action == "pause":
            if current.status not in {"queued", "running"}:
                raise HTTPException(status_code=409, detail="Only queued or running node runs can be paused")
            updates = {"status": "paused", "error": None}
            cancel = True
        elif action == "resume":
            if current.status != "paused":
                raise HTTPException(status_code=409, detail="Only paused node runs can be resumed")
            updates = {"status": "queued", "error": None}
            start_again = True
        elif action == "stop":
            if current.status not in _ACTIVE_RUN_STATUSES:
                raise HTTPException(status_code=409, detail="Only active node runs can be stopped")
            updates = {"status": "cancelled", "error": "用户停止了本次运行"}
            cancel = True
        elif action == "retry":
            if current.status not in {"failed", "cancelled", "skipped"}:
                raise HTTPException(status_code=409, detail="Only failed, cancelled or skipped node runs can be retried")
            now = _utc_now()
            retry_run = ProductionRun(
                id=f"run-{uuid.uuid4().hex}",
                node_id=current.node_id,
                status="queued",
                input_snapshot=current.input_snapshot,
                input_references=list(current.input_references),
                output_references=[],
                error=None,
                created_at=now,
                updated_at=now,
                attempt=current.attempt + 1,
                progress=0,
                duration_ms=None,
            )
            state.graph = state.graph.model_copy(update={"runs": [*state.graph.runs, retry_run]})
            await save_canvas_state(project_id, state)
            retry_job = _job_for_run(project_id, node, retry_run)
            start_again = True
        else:
            if current.status in {"succeeded", "cancelled", "skipped"}:
                raise HTTPException(status_code=409, detail="This node run cannot be skipped")
            updates = {"status": "skipped", "error": None, "progress": 100}
            cancel = True
        if retry_run is None:
            now = _utc_now()
            if updates.get("status") in _TERMINAL_RUN_STATUSES and "duration_ms" not in updates:
                updates["duration_ms"] = _duration_ms(current.created_at, now)
            updated = current.model_copy(update={**updates, "updated_at": now})
            _replace_run(state, updated)
            await save_canvas_state(project_id, state)
            job = _job_for_run(project_id, node, updated)
    if cancel:
        _cancel_node_task(run_id)
    if start_again:
        start_run_id = retry_run.id if retry_run is not None else run_id
        _start_node_task(project_id, start_run_id)
    if retry_run is not None:
        return NodeRunResponse(runs=[retry_run], jobs=[retry_job] if retry_job else [])
    return NodeRunResponse(runs=[updated], jobs=[job])
