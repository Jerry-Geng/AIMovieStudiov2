import json
import os
import tempfile
import unittest
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_driver_config
from api import routes_settings
from core.logic.job_ledger import read_job, upsert_job
from core.security import public_endpoint, redact_sensitive
from core.schemas.shot import GenerationRecipe


class DriverConfigRouteTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(routes_driver_config.router, prefix="/driver-config")
        self.client = TestClient(app)

    def test_status_uses_references_and_never_returns_credentials(self):
        secret_values = {
            "FAL_KEY": "fal-secret-value",
            "REPLICATE_API_TOKEN": "replicate-secret-value",
            "OPENAI_API_KEY": "openai-secret-value",
            "COMFY_AUTH_TOKEN": "comfy-secret-value",
        }
        settings = {
            "comfy_config": {
                "url": "https://comfy.example.test:8188/?token=query-secret",
                "auth_token": "comfy-secret-value",
            },
            "custom_workflows": [{
                "driver_id": "custom_storyboard",
                "display_name": "Custom Storyboard",
                "workflow_file": "custom_storyboard.json",
            }],
        }
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch.dict(os.environ, secret_values, clear=False), \
             patch.object(routes_driver_config, "_load_settings", return_value=settings), \
             patch.object(routes_driver_config, "get_custom_workflows", return_value=settings["custom_workflows"]), \
             patch.object(routes_driver_config, "WORKFLOWS_DIR", Path(temp_dir)), \
             patch.object(routes_driver_config, "_probe_comfy", new=AsyncMock(return_value=("healthy", "synthetic health check"))), \
             patch.object(routes_driver_config, "list_image_drivers", return_value=[]), \
             patch.object(routes_driver_config, "list_video_drivers", return_value=[]), \
             patch.object(routes_driver_config, "list_audio_drivers", return_value=[]):
            (Path(temp_dir) / "custom_storyboard.json").write_text("{}", encoding="utf-8")
            response = self.client.get("/driver-config")

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        serialized = json.dumps(body, ensure_ascii=False)
        for secret in secret_values.values():
            self.assertNotIn(secret, serialized)
        comfy = next(item for item in body["drivers"] if item["driver_id"] == "comfyui")
        self.assertEqual(comfy["status"], "healthy")
        self.assertEqual(comfy["endpoint"], "https://comfy.example.test:8188")
        self.assertEqual(comfy["credential_ref"], "server-side:COMFY_AUTH_TOKEN")
        self.assertTrue(comfy["credential_configured"])
        self.assertEqual(next(item for item in body["drivers"] if item["driver_id"] == "custom_storyboard")["status"], "ready")

    def test_comfy_settings_response_is_sanitized(self):
        secret = "comfy-auth-secret"
        settings = {"comfy_config": {"url": f"https://user:{secret}@127.0.0.1:8188/?token={secret}", "auth_token": secret}}
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch.object(routes_settings, "SETTINGS_FILE", Path(temp_dir) / "settings.json"), \
             patch.object(routes_settings, "VAULT_DIR", Path(temp_dir)), \
             patch.object(routes_settings, "_settings_cache", {"mtime": None, "data": {}}), \
             patch.object(routes_settings, "_load_settings", return_value=settings.copy()), \
             patch.dict(os.environ, {"COMFY_AUTH_TOKEN": secret}, clear=False):
            config = asyncio.run(routes_settings.get_comfy_config())
            self.assertNotIn("auth_token", config)
            self.assertTrue(config["auth_token_configured"])
            self.assertNotIn(secret, json.dumps(config))
            self.assertEqual(config["url"], "https://127.0.0.1:8188")

    def test_blank_comfy_token_save_preserves_existing_token(self):
        secret = "comfy-auth-secret"
        settings = {"comfy_config": {"url": "http://127.0.0.1:8188", "auth_token": secret}}
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch.object(routes_settings, "SETTINGS_FILE", Path(temp_dir) / "settings.json"), \
             patch.object(routes_settings, "_load_settings", return_value=settings), \
             patch.object(routes_settings, "_save_settings") as save_settings, \
             patch.dict(os.environ, {"COMFY_AUTH_TOKEN": secret}, clear=False):
            response = asyncio.run(routes_settings.save_comfy_config(routes_settings.SaveComfyConfigRequest(
                url="http://127.0.0.1:8188",
                auth_token="",
            )))
            self.assertEqual(response, {"status": "ok"})
            saved = save_settings.call_args.args[0]
            self.assertEqual(saved["comfy_config"]["auth_token"], secret)

    def test_custom_workflow_file_is_credential_safe(self):
        secret = "workflow-api-secret"
        settings = {"custom_workflows": []}
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch.object(routes_settings, "WORKFLOWS_DIR", Path(temp_dir)), \
             patch.object(routes_settings, "_load_settings", return_value=settings), \
             patch.object(routes_settings, "_save_settings"), \
             patch.object(routes_settings, "get_custom_workflows", return_value=[]), \
             patch.dict(os.environ, {}, clear=False):
            response = asyncio.run(routes_settings.register_workflow(routes_settings.RegisterWorkflowRequest(
                driver_id="credential_safe_workflow",
                display_name="Credential Safe Workflow",
                category="image",
                workflow_json={
                    "1": {"class_type": "KSampler", "inputs": {"seed": 42, "api_key": secret}},
                    "2": {"class_type": "LoadImage", "inputs": {"token": secret}},
                },
            )))
            self.assertEqual(response["status"], "ok")
            saved = json.loads((Path(temp_dir) / "credential_safe_workflow.json").read_text(encoding="utf-8"))
            serialized = json.dumps(saved)
            self.assertNotIn(secret, serialized)
            self.assertEqual(saved["1"]["inputs"]["api_key"], "[REDACTED]")
            self.assertEqual(saved["2"]["inputs"]["token"], "[REDACTED]")

    def test_sensitive_recipe_fields_are_redacted(self):
        recipe = GenerationRecipe(params={
            "loras": [{"name": "style.safetensors", "strength": 0.8}],
            "provider_api_key": "should-not-persist",
            "nested": {"authorization": "Bearer should-not-persist"},
        })
        dumped = recipe.model_dump()
        serialized = json.dumps(dumped)
        self.assertNotIn("should-not-persist", serialized)
        self.assertEqual(redact_sensitive({"normal": "ok", "api_key": "x"}), {"normal": "ok", "api_key": "[REDACTED]"})
        self.assertEqual(public_endpoint("https://user:secret@example.test/path?token=secret"), "https://example.test/path")

    def test_job_ledger_metadata_is_credential_safe(self):
        secret = "ledger-secret"
        with tempfile.TemporaryDirectory() as temp_dir:
            upsert_job(
                "synthetic",
                "job-1",
                project_id="project-1",
                status="completed",
                metadata={"token": secret, "label": "safe"},
                root=Path(temp_dir),
            )
            record = read_job("synthetic", "job-1", root=Path(temp_dir))
        self.assertIsNotNone(record)
        serialized = json.dumps(record)
        self.assertNotIn(secret, serialized)
        self.assertEqual(record["metadata"]["token"], "[REDACTED]")


if __name__ == "__main__":
    unittest.main()
