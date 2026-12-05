import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_projects, routes_workflow_templates


class WorkflowShareTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.templates_dir = self.root / "templates"
        self.vault_dir = self.root / "vault"
        (self.vault_dir / "demo-project").mkdir(parents=True)
        app = FastAPI()
        app.include_router(routes_workflow_templates.router, prefix="/settings")
        self.client = TestClient(app)
        self.addCleanup(self.temp_dir.cleanup)

    @staticmethod
    def workflow(secret="share-secret"):
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "present.safetensors"}},
            "2": {"class_type": "LoadImage", "inputs": {"image": "/assets/demo-project/private.png"}},
            "3": {"class_type": "KSampler", "inputs": {"api_key": secret, "seed": 1}},
        }

    def patches(self):
        return patch.multiple(
            routes_workflow_templates,
            TEMPLATES_DIR=self.templates_dir,
            VAULT_DIR=self.vault_dir,
        ), patch.object(routes_projects, "VAULT_DIR", self.vault_dir)

    def inventory(self):
        return {
            "available_nodes": ["CheckpointLoaderSimple", "LoadImage", "KSampler"],
            "available_models": {"checkpoints": ["present.safetensors"]},
        }

    def create_template(self):
        return self.client.post("/settings/templates/import", json={
            "template_id": "shareable",
            "name": "可分享工作流",
            "kind": "workflow",
            "payload": self.workflow(),
            "project_id": "demo-project",
            "inventory": self.inventory(),
        })

    def test_export_is_private_and_contains_dependencies(self):
        with self.patches()[0], self.patches()[1]:
            created = self.create_template()
            self.assertEqual(created.status_code, 201, created.text)
            exported = self.client.get("/settings/templates/shareable/share")
        self.assertEqual(exported.status_code, 200, exported.text)
        package = exported.json()
        encoded = json.dumps(package, ensure_ascii=False)
        self.assertEqual(package["format"], "ai-movie-studio-workflow-share")
        self.assertFalse(package["privacy"]["media_included"])
        self.assertNotIn("share-secret", encoded)
        self.assertNotIn("/assets/demo-project/private.png", encoded)
        self.assertEqual(package["dependencies"]["models"][0]["filename"], "present.safetensors")
        self.assertEqual(package["template"].get("project_bindings"), None)

    def test_preview_does_not_write_and_import_creates_safe_template(self):
        with self.patches()[0], self.patches()[1]:
            self.assertEqual(self.create_template().status_code, 201)
            package = self.client.get("/settings/templates/shareable/share").json()
            preview = self.client.post("/settings/templates/share/preview", json={
                "package": package,
                "inventory": self.inventory(),
            })
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertTrue(preview.json()["compatible"])
            self.assertTrue(preview.json()["importable"])
            self.assertEqual(len(list(self.templates_dir.glob("*.json"))), 1)

            imported = self.client.post("/settings/templates/share/import", json={
                "package": package,
                "inventory": self.inventory(),
                "project_id": "demo-project",
                "name": "分享副本",
            })
            self.assertEqual(imported.status_code, 201, imported.text)
            saved_path = self.templates_dir / f"{imported.json()['template']['id']}.json"
            saved = saved_path.read_text(encoding="utf-8")
        self.assertNotIn("share-secret", saved)
        self.assertNotIn("/assets/demo-project/private.png", saved)

    def test_preview_rejects_incompatible_or_media_package(self):
        package = {
            "format": "ai-movie-studio-workflow-share",
            "schema_version": 1,
            "compatibility": {"template_schema_version": 1, "min_app_version": "99.0.0"},
            "privacy": {"media_included": True, "credentials_redacted": True, "paths_redacted": True},
            "template": {"name": "future", "kind": "prompt", "payload": "hello"},
        }
        with self.patches()[0], self.patches()[1]:
            response = self.client.post("/settings/templates/share/preview", json={"package": package})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["compatible"])
        self.assertFalse(body["importable"])
        self.assertTrue(any("media" in error.lower() for error in body["errors"]))


if __name__ == "__main__":
    unittest.main()
