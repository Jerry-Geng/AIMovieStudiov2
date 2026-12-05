import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_projects, routes_workflow_templates


class WorkflowTemplateRepositoryTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(routes_workflow_templates.router, prefix="/settings")
        self.client = TestClient(app)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.templates_dir = self.root / "templates"
        self.vault_dir = self.root / "vault"
        self.project_dir = self.vault_dir / "demo-project"
        self.project_dir.mkdir(parents=True)
        with patch.object(routes_workflow_templates, "TEMPLATES_DIR", self.templates_dir), \
             patch.object(routes_workflow_templates, "VAULT_DIR", self.vault_dir), \
             patch.object(routes_projects, "VAULT_DIR", self.vault_dir):
            self._patches = []

    def tearDown(self):
        self.temp_dir.cleanup()

    def _patch_storage(self):
        return patch.multiple(
            routes_workflow_templates,
            TEMPLATES_DIR=self.templates_dir,
            VAULT_DIR=self.vault_dir,
        )

    @staticmethod
    def _workflow(model_name="present.safetensors"):
        return {
            "1": {
                "class_type": "CheckpointLoaderSimple",
                "inputs": {"ckpt_name": model_name},
            },
            "2": {
                "class_type": "KSampler",
                "inputs": {"seed": 1},
            },
        }

    def test_import_reports_missing_models_and_nodes(self):
        with self._patch_storage(), patch.object(routes_projects, "VAULT_DIR", self.vault_dir):
            response = self.client.post("/settings/templates/import", json={
                "name": "Incomplete workflow",
                "kind": "workflow",
                "payload": self._workflow("missing.safetensors"),
                "inventory": {
                    "available_nodes": ["KSampler"],
                    "available_models": {"checkpoints": []},
                },
            })

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        validation = body["validation"]
        self.assertEqual(validation["status"], "incomplete")
        self.assertEqual(validation["missing_nodes"], ["CheckpointLoaderSimple"])
        self.assertEqual([item["filename"] for item in validation["missing_models"]], ["missing.safetensors"])
        self.assertFalse(validation["complete"])

    def test_import_is_credential_safe_and_exportable(self):
        secret = "template-secret"
        with self._patch_storage():
            response = self.client.post("/settings/templates/import", json={
                "name": "Safe workflow",
                "kind": "workflow",
                "payload": {
                    **self._workflow(),
                    "3": {"class_type": "KSampler", "inputs": {"api_key": secret}},
                },
                "inventory": {
                    "available_nodes": ["CheckpointLoaderSimple", "KSampler"],
                    "available_models": {"checkpoints": ["present.safetensors"]},
                },
            })
            self.assertEqual(response.status_code, 201, response.text)
            template_id = response.json()["template"]["id"]
            stored = json.dumps(response.json()["template"], ensure_ascii=False)
            self.assertNotIn(secret, stored)

            exported = self.client.get(f"/settings/templates/{template_id}/export")

        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertNotIn(secret, json.dumps(exported.json(), ensure_ascii=False))
        self.assertEqual(exported.json()["format"], "ai-movie-studio-template")

    def test_versions_bindings_and_project_filter(self):
        with self._patch_storage(), patch.object(routes_projects, "VAULT_DIR", self.vault_dir):
            first = self.client.post("/settings/templates/import", json={
                "template_id": "story-workflow",
                "name": "Story workflow",
                "kind": "workflow",
                "payload": self._workflow(),
                "project_id": "demo-project",
                "inventory": {
                    "available_nodes": ["CheckpointLoaderSimple", "KSampler"],
                    "available_models": {"checkpoints": ["present.safetensors"]},
                },
            })
            self.assertEqual(first.status_code, 201, first.text)

            version = self.client.post("/settings/templates/story-workflow/versions", json={
                "payload": self._workflow("next.safetensors"),
                "inventory": {
                    "available_nodes": ["CheckpointLoaderSimple", "KSampler"],
                    "available_models": {"checkpoints": ["next.safetensors"]},
                },
            })
            self.assertEqual(version.status_code, 201, version.text)
            self.assertEqual(version.json()["version"], 2)

            binding = self.client.post("/settings/templates/story-workflow/bindings", json={
                "project_id": "demo-project",
                "alias": "主工作流",
            })
            self.assertEqual(binding.status_code, 201, binding.text)
            self.assertEqual(binding.json()["binding"]["alias"], "主工作流")

            listed = self.client.get("/settings/templates", params={"project_id": "demo-project"})

        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["templates"]), 1)
        summary = listed.json()["templates"][0]
        self.assertEqual(summary["current_version"], 2)
        self.assertEqual(summary["version_count"], 2)
        self.assertEqual(summary["project_bindings"][0]["alias"], "主工作流")

    def test_prompt_and_generator_group_validation(self):
        with self._patch_storage(), patch.object(routes_workflow_templates, "_known_generator_ids", return_value={"local-image"}):
            prompt = self.client.post("/settings/templates/validate", json={
                "kind": "prompt",
                "payload": "{{character.name}} in {{scene}}",
            })
            group = self.client.post("/settings/templates/validate", json={
                "kind": "generator_group",
                "payload": {"generators": [{"driver_id": "local-image"}, {"driver_id": "missing-driver"}]},
            })

        self.assertEqual(prompt.status_code, 200, prompt.text)
        self.assertEqual(prompt.json()["variables"], ["character.name", "scene"])
        self.assertEqual(group.status_code, 200, group.text)
        self.assertEqual(group.json()["missing_generators"], ["missing-driver"])

    def test_imported_export_package_creates_a_new_version(self):
        with self._patch_storage():
            first = self.client.post("/settings/templates/import", json={
                "template_id": "roundtrip",
                "name": "Roundtrip",
                "kind": "prompt",
                "payload": "first",
            })
            self.assertEqual(first.status_code, 201, first.text)
            exported = self.client.get("/settings/templates/roundtrip/export")
            package = exported.json()
            package["template"]["payload"] = "second"
            imported = self.client.post("/settings/templates/import", json=package)

        self.assertEqual(imported.status_code, 201, imported.text)
        self.assertFalse(imported.json()["created"])
        self.assertEqual(imported.json()["template"]["current_version"], 2)


if __name__ == "__main__":
    unittest.main()
