import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_canvas, routes_director_templates


class DirectorTemplateRouteTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(routes_director_templates.router, prefix="/director-templates")
        self.client = TestClient(app)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "vault"
        self.templates = self.root / "director-templates"
        self.source = self.vault / "source-project"
        self.target = self.vault / "target-project"
        self.source.mkdir(parents=True)
        self.target.mkdir(parents=True)
        self._write_project(self.source, "source-project", "asset-source", "shot-source", "source")
        self._write_project(self.target, "target-project", "asset-target", "shot-target", "target")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _storage(self):
        return patch.multiple(
            routes_director_templates,
            TEMPLATES_DIR=self.templates,
            VAULT_DIR=self.vault,
        )

    def _canvas(self, project_id: str, asset_id: str, shot_id: str, label: str):
        return {
            "graph": {
                "schema_version": 1,
                "nodes": [{
                    "id": f"node-{label}",
                    "kind": "image",
                    "title": f"{label} generator",
                    "config": {
                        "asset_id": asset_id,
                        "reference_image_paths": [f"/assets/{project_id}/{asset_id}/ref.png"],
                        "generator_group": {"items": [{"shot_id": shot_id}], "strength": 0.7},
                    },
                    "inputs": [],
                    "outputs": [],
                }],
                "connections": [],
                "runs": [],
                "media_references": [{
                    "id": f"media-{label}",
                    "kind": "asset",
                    "source_id": asset_id,
                    "version_id": "v1",
                    "url": f"/assets/{project_id}/{asset_id}/ref.png",
                    "snapshot": {"asset_id": asset_id, "label": label},
                    "created_at": "2026-12-05T00:00:00Z",
                }],
            },
            "positions": {f"graph:node-{label}": {"x": 10, "y": 20}},
            "notes": [],
            "edges": [],
            "groups": [],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        }

    def _write_project(self, project_dir: Path, project_id: str, asset_id: str, shot_id: str, label: str):
        project_dir.joinpath("project.json").write_text(json.dumps({"name": project_id}), encoding="utf-8")
        project_dir.joinpath("assets.json").write_text(json.dumps([{
            "id": asset_id,
            "project_id": project_id,
            "type": "character",
            "name": f"{label} character",
            "primary_image": f"/assets/{project_id}/{asset_id}/ref.png",
            "thumbnail": f"/assets/{project_id}/{asset_id}/ref.png",
            "description": f"{label} asset",
        }]), encoding="utf-8")
        project_dir.joinpath("shots.json").write_text(json.dumps([{"id": shot_id, "name": f"{label} shot"}]), encoding="utf-8")
        project_dir.joinpath("canvas.json").write_text(json.dumps(self._canvas(project_id, asset_id, shot_id, label)), encoding="utf-8")

    def test_template_snapshot_and_instance_are_independent(self):
        with self._storage(), patch.object(routes_canvas, "VAULT_DIR", self.vault):
            created = self.client.post("/director-templates", json={
                "name": "Reusable director",
                "source_project_id": "source-project",
            })
            self.assertEqual(created.status_code, 201, created.text)
            template = created.json()["template"]
            self.assertEqual(template["current_version"], 1)
            self.assertEqual(template["versions"][0]["snapshot"]["asset_references"][0]["source_asset_id"], "asset-source")

            instantiated = self.client.post(f"/director-templates/{template['id']}/instantiate", json={
                "target_project_id": "target-project",
                "asset_mapping": {"asset-source": "asset-target"},
                "shot_mapping": {"shot-source": "shot-target"},
            })
            self.assertEqual(instantiated.status_code, 201, instantiated.text)
            self.assertEqual(instantiated.json()["summary"]["unresolved_references"], 0)

            target_canvas = json.loads((self.target / "canvas.json").read_text(encoding="utf-8"))
            nodes = target_canvas["graph"]["nodes"]
            cloned = next(node for node in nodes if node["title"] == "source generator")
            self.assertNotEqual(cloned["id"], "node-source")
            self.assertEqual(cloned["config"]["asset_id"], "asset-target")
            self.assertEqual(cloned["config"]["generator_group"]["items"][0]["shot_id"], "shot-target")
            self.assertEqual(cloned["config"]["reference_image_paths"], ["/assets/target-project/asset-target/ref.png"])
            self.assertEqual(json.loads((self.source / "canvas.json").read_text(encoding="utf-8"))["graph"]["nodes"][0]["id"], "node-source")

    def test_template_version_update_does_not_change_existing_instance(self):
        with self._storage(), patch.object(routes_canvas, "VAULT_DIR", self.vault):
            created = self.client.post("/director-templates", json={
                "name": "Stable director",
                "source_project_id": "source-project",
            })
            template_id = created.json()["template"]["id"]
            first_instance = self.client.post(f"/director-templates/{template_id}/instantiate", json={
                "target_project_id": "target-project",
                "asset_mapping": {"asset-source": "asset-target"},
                "shot_mapping": {"shot-source": "shot-target"},
            })
            self.assertEqual(first_instance.status_code, 201, first_instance.text)
            before = json.loads((self.target / "canvas.json").read_text(encoding="utf-8"))

            source_canvas = self._canvas("source-project", "asset-source", "shot-source", "source")
            source_canvas["graph"]["nodes"][0]["config"]["strength"] = 2.0
            (self.source / "canvas.json").write_text(json.dumps(source_canvas), encoding="utf-8")
            version = self.client.post(f"/director-templates/{template_id}/versions", json={
                "source_project_id": "source-project",
                "description": "Updated defaults",
            })
            self.assertEqual(version.status_code, 201, version.text)
            self.assertEqual(version.json()["version"], 2)

            after = json.loads((self.target / "canvas.json").read_text(encoding="utf-8"))

        old_clone = next(node for node in before["graph"]["nodes"] if node["title"] == "source generator")
        new_clone = next(node for node in after["graph"]["nodes"] if node["title"] == "source generator")
        self.assertNotIn("strength", old_clone["config"])
        self.assertNotIn("strength", new_clone["config"])
        self.assertEqual(after["graph"]["nodes"], before["graph"]["nodes"])

    def test_unmapped_references_become_explicit_placeholders(self):
        with self._storage(), patch.object(routes_canvas, "VAULT_DIR", self.vault):
            created = self.client.post("/director-templates", json={
                "name": "Needs mapping",
                "source_project_id": "source-project",
            })
            template_id = created.json()["template"]["id"]
            response = self.client.post(f"/director-templates/{template_id}/instantiate", json={
                "target_project_id": "target-project",
            })

        self.assertEqual(response.status_code, 201, response.text)
        unresolved = response.json()["instance"]["unresolved_references"]
        self.assertTrue(any(item["kind"] == "asset" for item in unresolved))
        self.assertTrue(any(item["kind"] == "shot" for item in unresolved))
        target_canvas = json.loads((self.target / "canvas.json").read_text(encoding="utf-8"))
        cloned = next(node for node in target_canvas["graph"]["nodes"] if node["title"] == "source generator")
        self.assertTrue(cloned["config"]["asset_id"].startswith("template-asset:"))
        self.assertTrue(cloned["config"]["generator_group"]["items"][0]["shot_id"].startswith("template-shot:"))


if __name__ == "__main__":
    unittest.main()
