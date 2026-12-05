"""Versioned data contracts for the executable production graph."""

from typing import Any, Literal

from pydantic import BaseModel, Field


PRODUCTION_GRAPH_SCHEMA_VERSION = 1

PortType = Literal[
    "text",
    "screenplay",
    "asset",
    "image",
    "video",
    "audio",
    "shot_plan",
    "parameters",
]
NodeKind = Literal[
    "text",
    "screenplay",
    "asset",
    "image",
    "video",
    "audio",
    "timeline",
    "export",
]
RunStatus = Literal[
    "queued",
    "running",
    "paused",
    "succeeded",
    "failed",
    "cancelled",
]


class ProductionPort(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    type: PortType
    required: bool = False
    multiple: bool = False


class ProductionNode(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: NodeKind
    title: str = Field(default="", max_length=256)
    config: dict[str, Any] = Field(default_factory=dict)
    inputs: list[ProductionPort] = Field(default_factory=list, max_length=128)
    outputs: list[ProductionPort] = Field(default_factory=list, max_length=128)


class ProductionConnection(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    source_node_id: str = Field(min_length=1, max_length=128)
    source_port_id: str = Field(min_length=1, max_length=128)
    target_node_id: str = Field(min_length=1, max_length=128)
    target_port_id: str = Field(min_length=1, max_length=128)


class ProductionRun(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    node_id: str = Field(min_length=1, max_length=128)
    status: RunStatus
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    output_references: list[str] = Field(default_factory=list, max_length=128)
    error: str | None = Field(default=None, max_length=10_000)


class ProductionMediaReference(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["asset", "image", "video", "audio", "take", "timeline_clip"]
    source_id: str = Field(min_length=1, max_length=128)
    version_id: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=4_096)


class ProductionGraph(BaseModel):
    schema_version: int = Field(default=PRODUCTION_GRAPH_SCHEMA_VERSION, ge=1)
    nodes: list[ProductionNode] = Field(default_factory=list, max_length=2_000)
    connections: list[ProductionConnection] = Field(default_factory=list, max_length=4_000)
    runs: list[ProductionRun] = Field(default_factory=list, max_length=10_000)
    media_references: list[ProductionMediaReference] = Field(default_factory=list, max_length=10_000)


def empty_production_graph() -> ProductionGraph:
    return ProductionGraph(schema_version=PRODUCTION_GRAPH_SCHEMA_VERSION)


def migrate_production_graph(value: Any) -> ProductionGraph:
    """Load a graph from current or legacy canvas data without mutating it."""
    if value is None:
        return empty_production_graph()
    if not isinstance(value, dict):
        raise ValueError("Production graph must be an object")

    version = value.get("schema_version", 0)
    if not isinstance(version, int) or version < 0:
        raise ValueError("Invalid production graph schema version")
    if version > PRODUCTION_GRAPH_SCHEMA_VERSION:
        raise ValueError("Production graph schema is newer than this server")

    migrated = dict(value)
    migrated["schema_version"] = PRODUCTION_GRAPH_SCHEMA_VERSION
    return ProductionGraph.model_validate(migrated)
