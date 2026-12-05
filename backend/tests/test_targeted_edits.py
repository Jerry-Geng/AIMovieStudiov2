import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.drivers.base import DriverCategory, DriverInfo, GenerationStatus, ImageGenerationResponse
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_shots


class TargetedEditTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "assets.json").write_text(json.dumps([
            {"id": "asset-ada", "name": "Ada", "type": "character", "primary_image": "/assets/demo/ada.png"},
            {"id": "asset-mira", "name": "Mira", "type": "character", "primary_image": "/assets/demo/mira.png"},
        ]), encoding="utf-8")
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1",
                "project_id": "demo",
                "name": "Two shot",
                "scene_id": None,
                "assets": [
                    {"asset_id": "asset-ada", "asset_name": "Ada", "role": "character"},
                    {"asset_id": "asset-mira", "asset_name": "Mira", "role": "character"},
                ],
                "frame_image_path": "/assets/demo/source.png",
                "generation_recipe": {"params": {"frame_revision": 3, "width": 1024, "height": 768}},
            },
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_shots.router, prefix="/shots")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_shots, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(routes_shots._vault_lock_depth.clear)

        self.driver_info = DriverInfo(
            driver_id="synthetic-edit",
            display_name="Synthetic Edit",
            category=DriverCategory.LOCAL,
            supported_features=["image_to_image", "multi_reference"],
            max_reference_images=3,
            max_total_references=3,
            supports_loras=True,
        )
        self.requests = []

        async def generate(request):
            self.requests.append(request)
            return ImageGenerationResponse(
                job_id="job-targeted",
                status=GenerationStatus.IN_QUEUE,
                metadata={"samplers": [{"cfg": 1, "steps": 4}]},
            )

        self.driver = SimpleNamespace(get_info=lambda: self.driver_info, generate=generate)

    def test_targeted_edit_limits_references_and_persists_source_revision(self):
        with patch.object(routes_shots, "get_image_driver", return_value=self.driver):
            response = self.client.post("/shots/targeted-edit", json={
                "project_id": "demo",
                "shot_id": "shot-1",
                "prompt": "Change Ada's expression to a restrained smile",
                "model_id": "synthetic-edit",
                "edit_scope": "expression",
                "target_asset_id": "asset-ada",
                "source_frame_version": 3,
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.reference_image_paths, ["/assets/demo/source.png", "/assets/demo/ada.png"])
        self.assertNotIn("mira.png", request.reference_image_paths)
        self.assertIn("Only modify Ada", request.prompt)
        self.assertEqual(request.extra_params["edit_scope"], "expression")

        saved_shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        recipe = saved_shots[0]["generation_recipe"]
        self.assertEqual(recipe["params"]["edit"]["target_asset_id"], "asset-ada")
        self.assertEqual(recipe["params"]["edit"]["source_frame_path"], "/assets/demo/source.png")
        self.assertEqual(recipe["params"]["edit"]["source_frame_version"], 3)
        self.assertEqual(recipe["params"]["frame_revision"], 4)
        self.assertEqual(saved_shots[0]["frame_revision"], 4)

    def test_character_edit_requires_a_bound_target(self):
        with patch.object(routes_shots, "get_image_driver", return_value=self.driver):
            response = self.client.post("/shots/targeted-edit", json={
                "project_id": "demo",
                "shot_id": "shot-1",
                "prompt": "Change the character",
                "model_id": "synthetic-edit",
                "edit_scope": "character",
                "target_asset_id": "asset-not-bound",
            })
        self.assertEqual(response.status_code, 400, response.text)


if __name__ == "__main__":
    unittest.main()
