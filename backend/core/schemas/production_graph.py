"""Versioned data contracts for the executable production graph."""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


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
    "skipped",
]

PORT_COMPATIBILITY: dict[PortType, set[PortType]] = {
    "text": {"text"},
    "screenplay": {"screenplay", "shot_plan"},
    "asset": {"asset"},
    "image": {"image"},
    "video": {"video"},
    "audio": {"audio"},
    "shot_plan": {"shot_plan"},
    "parameters": {"parameters"},
}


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
    input_references: list[str] = Field(default_factory=list, max_length=128)
    output_references: list[str] = Field(default_factory=list, max_length=128)
    error: str | None = Field(default=None, max_length=10_000)
    created_at: str = ""
    updated_at: str = ""
    attempt: int = Field(default=1, ge=1, le=10_000)
    progress: int = Field(default=0, ge=0, le=100)
    duration_ms: int | None = Field(default=None, ge=0, le=604_800_000)


class ProductionMediaReference(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: Literal["asset", "shot", "image", "video", "audio", "take", "timeline_clip", "node_output"]
    source_id: str = Field(min_length=1, max_length=128)
    version_id: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=4_096)
    snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class ProductionGraph(BaseModel):
    schema_version: int = Field(default=PRODUCTION_GRAPH_SCHEMA_VERSION, ge=1)
    nodes: list[ProductionNode] = Field(default_factory=list, max_length=2_000)
    connections: list[ProductionConnection] = Field(default_factory=list, max_length=4_000)
    runs: list[ProductionRun] = Field(default_factory=list, max_length=10_000)
    media_references: list[ProductionMediaReference] = Field(default_factory=list, max_length=10_000)

    @model_validator(mode="after")
    def validate_connections(self) -> "ProductionGraph":
        _validate_graph_connections(self)
        return self


def _validate_graph_connections(graph: ProductionGraph) -> None:
    nodes: dict[str, ProductionNode] = {}
    for node in graph.nodes:
        if node.id in nodes:
            raise ValueError(f"Duplicate production node id: {node.id}")
        nodes[node.id] = node
        port_ids: set[str] = set()
        for port in [*node.inputs, *node.outputs]:
            if port.id in port_ids:
                raise ValueError(f"Duplicate port id in node {node.id}: {port.id}")
            port_ids.add(port.id)

    connection_ids: set[str] = set()
    occupied_inputs: set[tuple[str, str]] = set()
    for connection in graph.connections:
        if connection.id in connection_ids:
            raise ValueError(f"Duplicate production connection id: {connection.id}")
        connection_ids.add(connection.id)
        if connection.source_node_id == connection.target_node_id:
            raise ValueError("Production graph connections cannot point to the same node")
        source_node = nodes.get(connection.source_node_id)
        target_node = nodes.get(connection.target_node_id)
        if source_node is None or target_node is None:
            raise ValueError("Production connection references an unknown node")
        source_port = next((port for port in source_node.outputs if port.id == connection.source_port_id), None)
        target_port = next((port for port in target_node.inputs if port.id == connection.target_port_id), None)
        if source_port is None or target_port is None:
            raise ValueError("Production connection references an unknown output or input port")
        if target_port.type not in PORT_COMPATIBILITY[source_port.type]:
            raise ValueError(
                f"Incompatible production port types: {source_port.type} -> {target_port.type}"
            )
        target_key = (target_node.id, target_port.id)
        if not target_port.multiple and target_key in occupied_inputs:
            raise ValueError(f"Input port does not accept multiple connections: {target_node.id}:{target_port.id}")
        occupied_inputs.add(target_key)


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
