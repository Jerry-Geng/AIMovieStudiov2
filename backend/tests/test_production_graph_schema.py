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
                "input_snapshot": {"source_id": "script-v1"}, "output_references": ["plan-v1"], "error": None,
            }],
            "media_references": [{
                "id": "ref-1", "kind": "asset", "source_id": "cast",
                "version_id": "cast-v2", "url": "/assets/demo/cast/v2.png",
            }],
        }
        response = self.client.put("/canvas/demo", json={"graph": graph})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["graph"], graph)
        self.assertEqual(self.client.get("/canvas/demo").json()["graph"], graph)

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
