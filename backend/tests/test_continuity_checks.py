import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.drivers.base import DriverCategory, DriverInfo
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_continuity


class ContinuityCheckTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "scenes.json").write_text(json.dumps([
            {"id": "scene-1", "name": "开场"},
        ]), encoding="utf-8")
        (project / "assets.json").write_text(json.dumps([
            {
                "id": "asset-ready",
                "name": "主角",
                "type": "character",
                "primary_image": "/assets/demo/ready.png",
            },
        ]), encoding="utf-8")
        (project / "ready.png").write_bytes(b"synthetic")
        (project / "one.png").write_bytes(b"synthetic")
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-ready",
                "scene_id": "scene-1",
                "name": "已准备镜头",
                "assets": [{"asset_id": "asset-ready", "asset_name": "主角", "role": "character"}],
            },
            {
                "id": "shot-bad",
                "scene_id": "scene-1",
                "name": "待修复镜头",
                "assets": [{"asset_id": "asset-missing", "asset_name": "缺失角色", "role": "character"}],
            },
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_continuity.router, prefix="/continuity")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_continuity, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

        self.image_info = DriverInfo(
            driver_id="synthetic-image",
            display_name="Synthetic Image",
            category=DriverCategory.LOCAL,
            supported_features=["text_to_image"],
            max_reference_images=1,
            max_total_references=1,
            supports_loras=True,
        )
        self.image_driver = SimpleNamespace(get_info=lambda: self.image_info)

    def test_missing_asset_prompt_and_model_are_located(self):
        with patch.object(routes_continuity, "get_image_driver", return_value=None):
            response = self.client.post("/continuity/demo", json={
                "kind": "image",
                "items": [{
                    "shot_id": "shot-bad",
                    "model_id": "not-installed",
                    "prompt": "",
                    "prompt_confirmed": False,
                }],
            })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertFalse(payload["valid"])
        codes = {issue["code"] for issue in payload["issues"]}
        self.assertTrue({"missing_asset", "prompt_missing", "prompt_unconfirmed", "model_incompatible"} <= codes)
        missing = next(issue for issue in payload["issues"] if issue["code"] == "missing_asset")
        self.assertEqual(missing["shot_id"], "shot-bad")
        self.assertEqual(missing["scene_id"], "scene-1")
        self.assertEqual(missing["asset_id"], "asset-missing")

    def test_reference_limit_duplicate_and_lora_capability_are_reported(self):
        limited_info = self.image_info.model_copy(update={
            "supported_features": ["text_to_image", "image_to_image"],
            "supports_loras": False,
        })
        limited_driver = SimpleNamespace(get_info=lambda: limited_info)
        with patch.object(routes_continuity, "get_image_driver", return_value=limited_driver):
            response = self.client.post("/continuity/demo", json={
                "kind": "image",
                "items": [{
                    "shot_id": "shot-ready",
                    "model_id": "synthetic-image",
                    "prompt": "A prepared shot",
                    "prompt_confirmed": True,
                    "reference_image_paths": ["/assets/demo/one.png", "/assets/demo/one.png"],
                    "loras": [{"name": "style.safetensors", "strength": 0.8}],
                }],
            })
        self.assertEqual(response.status_code, 200, response.text)
        codes = {issue["code"] for issue in response.json()["issues"]}
        self.assertIn("reference_conflict", codes)
        self.assertIn("reference_limit_exceeded", codes)
        self.assertIn("model_incompatible", codes)

    def test_valid_image_check_passes(self):
        with patch.object(routes_continuity, "get_image_driver", return_value=self.image_driver):
            response = self.client.post("/continuity/demo", json={
                "kind": "image",
                "items": [{
                    "shot_id": "shot-ready",
                    "model_id": "synthetic-image",
                    "prompt": "A prepared shot",
                    "prompt_confirmed": True,
                }],
            })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["summary"], {"errors": 0, "warnings": 0})
        self.assertTrue(payload["results"][0]["valid"])


if __name__ == "__main__":
    unittest.main()
