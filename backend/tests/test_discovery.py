import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_discovery, routes_projects, routes_scenes, routes_shots, routes_workflow_templates


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "demo"
        self.project.mkdir()
        self.template_root = self.root / "templates"
        self.template_root.mkdir()
        self.mapped = self.root / "mapped"
        self.mapped.mkdir()
        (self.mapped / "qwen-workflow.json").write_text(json.dumps({"template": "{{prompt}}"}), encoding="utf-8")
        (self.project / "assets.json").write_text(json.dumps([{
            "id": "asset-1", "project_id": "demo", "type": "character", "name": "Mara",
            "version": 3, "primary_image": "/assets/demo/asset-1/primary.png", "tags": ["hero"],
            "updated_at": "2026-12-06T00:00:00Z",
        }]), encoding="utf-8")
        (self.project / "sync_mappings.json").write_text(json.dumps({"mappings": [{
            "id": "sync-1", "name": "NAS", "source_root": str(self.mapped),
            "target_root": str(self.root / "target"), "direction": "bidirectional", "enabled": True,
        }]}), encoding="utf-8")
        (self.root / "world_cards.json").write_text(json.dumps({"cards": [{
            "id": "card-1", "project_id": "demo", "kind": "character", "name": "Mara Card",
            "scope": "project", "linked_asset_id": "asset-1", "revision": 2,
            "summary": "A durable character card.",
        }]}), encoding="utf-8")
        self.template_root.joinpath("local-template.json").write_text(json.dumps({
            "schema_version": 1, "id": "local-template", "name": "Local Prompt", "kind": "prompt",
            "description": "Local prompt", "current_version": 1, "versions": [{
                "version": 1, "validation": {"status": "valid"}, "payload": {"template": "hi"},
            }], "project_bindings": [], "created_at": "2026-12-06T00:00:00Z",
            "updated_at": "2026-12-06T00:00:00Z",
        }), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_discovery.router, prefix="/discovery")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.patches = [
            patch.object(routes_discovery, "VAULT_DIR", self.root),
            patch.object(routes_projects, "VAULT_DIR", self.root),
            patch.object(routes_discovery, "TEMPLATES_DIR", self.template_root),
            patch.object(routes_scenes, "VAULT_DIR", self.root),
            patch.object(routes_shots, "VAULT_DIR", self.root),
            patch.object(routes_workflow_templates, "VAULT_DIR", self.root),
            patch.object(routes_workflow_templates, "TEMPLATES_DIR", self.template_root),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_searches_project_records_and_mapped_files_without_media_reads(self):
        response = self.client.get("/discovery/demo")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        kinds = {item["kind"] for item in payload["results"]}
        self.assertTrue({"asset", "world_card", "workflow_template", "mapping"}.issubset(kinds))
        self.assertFalse(any(item["kind"] == "file" for item in payload["results"]))

        searched = self.client.get("/discovery/demo", params={"q": "qwen"})
        self.assertEqual(searched.status_code, 200, searched.text)
        files = [item for item in searched.json()["results"] if item["kind"] == "file"]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["reference"]["relative_path"], "qwen-workflow.json")
        self.assertIn("import_template", files[0]["actions"])
        self.assertNotIn("payload", files[0])

    def test_recent_and_scene_binding_are_persistent_and_traceable(self):
        recent = self.client.post("/discovery/demo/recent", json={
            "reference_id": "asset:asset-1", "kind": "asset", "action": "open",
        })
        self.assertEqual(recent.status_code, 200, recent.text)
        recent_only = self.client.get("/discovery/demo", params={"recent_only": "true"})
        self.assertEqual(recent_only.status_code, 200)
        self.assertEqual([item["id"] for item in recent_only.json()["results"]], ["asset:asset-1"])

        (self.project / "scenes.json").write_text(json.dumps([{
            "id": "scene-1", "project_id": "demo", "name": "Opening", "reference_assets": [],
        }]), encoding="utf-8")
        (self.project / "shots.json").write_text("[]", encoding="utf-8")
        bound = self.client.post("/discovery/demo/references", json={
            "reference_id": "world-card:card-1", "target_type": "scene", "target_id": "scene-1",
        })
        self.assertEqual(bound.status_code, 200, bound.text)
        scene = json.loads((self.project / "scenes.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(scene["reference_assets"][0]["asset_id"], "asset-1")
        self.assertEqual(bound.json()["asset"]["version"], 3)

    def test_mapped_json_can_be_imported_as_a_template(self):
        response = self.client.post("/discovery/demo/templates/import-file", json={
            "reference_id": "file:sync-1:source:qwen-workflow.json",
            "name": "Imported Prompt",
            "kind": "prompt",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "imported")
        self.assertEqual(response.json()["summary"]["name"], "Imported Prompt")


if __name__ == "__main__":
    unittest.main()
