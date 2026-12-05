import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_canvas
from core.schemas.production_graph import migrate_production_graph


class ProductionGraphSchemaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        override = patch.object(routes_canvas, "VAULT_DIR", self.vault)
        override.start()
        self.addCleanup(override.stop)
        app = FastAPI()
        app.include_router(routes_canvas.router, prefix="/canvas")
        self.client = TestClient(app)

    def test_legacy_canvas_gets_an_empty_versioned_graph(self):
        (self.project_dir / "canvas.json").write_text(json.dumps({
            "positions": {"scene:one": {"x": 1, "y": 2}},
            "notes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1},
        }))
        response = self.client.get("/canvas/demo")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["positions"]["scene:one"], {"x": 1, "y": 2})
        self.assertEqual(payload["graph"], {
            "schema_version": 1, "nodes": [], "connections": [], "runs": [], "media_references": [],
        })

    def test_graph_round_trip_preserves_ports_runs_and_media_versions(self):
        graph = {
            "schema_version": 1,
            "nodes": [{
                "id": "script", "kind": "screenplay", "title": "剧本",
                "config": {"source_id": "script-v1"},
                "inputs": [{"id": "prompt", "name": "文本", "type": "text", "required": True, "multiple": False}],
                "outputs": [{"id": "plan", "name": "分镜计划", "type": "shot_plan", "required": False, "multiple": True}],
            }],
            "connections": [],
            "runs": [{
                "id": "run-1", "node_id": "script", "status": "succeeded",
                "input_snapshot": {"source_id": "script-v1"}, "input_references": [], "output_references": ["plan-v1"], "error": None,
                "created_at": "", "updated_at": "", "attempt": 1, "progress": 0, "duration_ms": None,
            }],
            "media_references": [{
                "id": "ref-1", "kind": "asset", "source_id": "cast",
                "version_id": "cast-v2", "url": "/assets/demo/cast/v2.png",
                "snapshot": {}, "created_at": "",
            }],
        }
        response = self.client.put("/canvas/demo", json={"graph": graph})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["graph"], graph)
        self.assertEqual(self.client.get("/canvas/demo").json()["graph"], graph)

    def test_canvas_groups_round_trip_without_changing_graph(self):
        groups = [{
            "id": "group-main",
            "title": "主场景",
            "node_ids": ["scene:one", "shot:one"],
            "collapsed": True,
        }]
        response = self.client.put("/canvas/demo", json={"groups": groups})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["groups"], groups)
        self.assertEqual(payload["graph"]["schema_version"], 1)
        self.assertEqual(self.client.get("/canvas/demo").json()["groups"], groups)

    def test_media_reference_registration_is_idempotent_and_keeps_snapshot(self):
        request = {
            "kind": "asset",
            "source_id": "cast",
            "version_id": "cast-v2",
            "url": "/assets/demo/cast/primary-v2.png",
            "snapshot": {"name": "Ada", "prompt": "original"},
        }
        first = self.client.post("/canvas/demo/media-references", json=request)
        self.assertEqual(first.status_code, 201, first.text)
        reference = first.json()
        self.assertEqual(reference["source_id"], "cast")
        self.assertEqual(reference["version_id"], "cast-v2")
        self.assertEqual(reference["snapshot"]["prompt"], "original")

        second = self.client.post("/canvas/demo/media-references", json={
            **request, "snapshot": {"name": "Ada", "prompt": "changed"},
        })
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["id"], reference["id"])
        self.assertEqual(second.json()["snapshot"]["prompt"], "original")
        listed = self.client.get("/canvas/demo/media-references")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([item["id"] for item in listed.json()], [reference["id"]])

    def test_future_schema_is_rejected_without_overwriting_file(self):
        original = {"schema_version": 99, "nodes": []}
        with self.assertRaises(ValueError):
            migrate_production_graph(original)
        self.assertEqual(original, {"schema_version": 99, "nodes": []})

    def test_invalid_port_type_is_rejected_by_canvas_api(self):
        response = self.client.put("/canvas/demo", json={"graph": {
            "schema_version": 1,
            "nodes": [{
                "id": "bad", "kind": "screenplay", "inputs": [{
                    "id": "input", "name": "输入", "type": "unknown",
                }],
            }],
        }})
        self.assertEqual(response.status_code, 422)

    def test_typed_connections_round_trip_and_restore(self):
        graph = {
            "schema_version": 1,
            "nodes": [
                {
                    "id": "prompt-source", "kind": "text", "title": "提示词",
                    "outputs": [{"id": "text", "name": "文本", "type": "text"}],
                },
                {
                    "id": "image-node", "kind": "image", "title": "图片生成",
                    "inputs": [{"id": "prompt", "name": "提示词", "type": "text"}],
                    "outputs": [{"id": "image", "name": "图片", "type": "image"}],
                },
                {
                    "id": "video-node", "kind": "video", "title": "视频生成",
                    "inputs": [{"id": "image", "name": "首帧", "type": "image"}],
                },
            ],
            "connections": [
                {
                    "id": "prompt-link", "source_node_id": "prompt-source", "source_port_id": "text",
                    "target_node_id": "image-node", "target_port_id": "prompt",
                },
                {
                    "id": "image-link", "source_node_id": "image-node", "source_port_id": "image",
                    "target_node_id": "video-node", "target_port_id": "image",
                },
            ],
        }
        response = self.client.put("/canvas/demo", json={"graph": graph})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/canvas/demo").json()["graph"]["connections"], graph["connections"])

    def test_incompatible_connection_is_rejected_before_write(self):
        response = self.client.put("/canvas/demo", json={"graph": {
            "schema_version": 1,
            "nodes": [
                {"id": "source", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]},
                {"id": "target", "kind": "image", "inputs": [{"id": "reference", "name": "参考", "type": "asset"}]},
            ],
            "connections": [{
                "id": "bad-link", "source_node_id": "source", "source_port_id": "text",
                "target_node_id": "target", "target_port_id": "reference",
            }],
        }})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get("/canvas/demo").json()["graph"]["connections"], [])

    def test_unknown_port_and_duplicate_single_input_are_rejected(self):
        unknown_port = self.client.put("/canvas/demo", json={"graph": {
            "schema_version": 1,
            "nodes": [
                {"id": "source", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]},
                {"id": "target", "kind": "image", "inputs": [{"id": "prompt", "name": "提示词", "type": "text"}]},
            ],
            "connections": [{
                "id": "bad-port", "source_node_id": "source", "source_port_id": "missing",
                "target_node_id": "target", "target_port_id": "prompt",
            }],
        }})
        self.assertEqual(unknown_port.status_code, 422)

        duplicate_input = self.client.put("/canvas/demo", json={"graph": {
            "schema_version": 1,
            "nodes": [
                {"id": "source-a", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]},
                {"id": "source-b", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]},
                {"id": "target", "kind": "image", "inputs": [{"id": "prompt", "name": "提示词", "type": "text", "multiple": False}]},
            ],
            "connections": [
                {"id": "first", "source_node_id": "source-a", "source_port_id": "text", "target_node_id": "target", "target_port_id": "prompt"},
                {"id": "second", "source_node_id": "source-b", "source_port_id": "text", "target_node_id": "target", "target_port_id": "prompt"},
            ],
        }})
        self.assertEqual(duplicate_input.status_code, 422)
