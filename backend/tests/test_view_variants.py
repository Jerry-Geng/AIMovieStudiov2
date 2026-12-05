import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_view_variants


class ViewVariantRouteTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1",
                "name": "Single frame source",
                "angle_images": {},
            },
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_view_variants.router, prefix="/view-variants")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_view_variants, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_registers_view_type_and_single_image_source_without_reading_media(self):
        response = self.client.post("/view-variants/demo/shot-1", json={
            "variants": [
                {
                    "kind": "camera_angle",
                    "label": "back right",
                    "path": "/assets/demo/images/back-right.png",
                    "source_shot_id": "shot-1",
                    "source_image_path": "/assets/demo/shots/shot-1/frame.png",
                    "model_id": "qwen_multiangle",
                    "prompt": "same subject, back-right view",
                    "angle": "back_right",
                    "projection": "perspective",
                    "metadata": {"source": "single_frame"},
                },
                {
                    "kind": "panorama",
                    "label": "equirectangular panorama",
                    "path": "/assets/demo/images/panorama.png",
                    "source_shot_id": "shot-1",
                    "source_image_path": "/assets/demo/shots/shot-1/frame.png",
                    "model_id": "qwen_image_edit",
                    "prompt": "equirectangular environment panorama",
                    "projection": "equirectangular",
                },
            ],
        })
        self.assertEqual(response.status_code, 200, response.text)
        variants = response.json()["variants"]
        self.assertEqual(len(variants), 2)
        self.assertEqual({item["kind"] for item in variants}, {"camera_angle", "panorama"})
        self.assertTrue(all(item["source_image_path"].endswith("frame.png") for item in variants))

        shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        self.assertEqual(shots[0]["angle_images"]["back_right"], "/assets/demo/images/back-right.png")
        self.assertEqual(shots[0]["panorama_path"], "/assets/demo/images/panorama.png")
        self.assertEqual(len(shots[0]["view_variants"]), 2)

    def test_rejects_variant_from_another_shot_without_mutation(self):
        response = self.client.post("/view-variants/demo/shot-1", json={
            "variants": [{
                "kind": "camera_angle",
                "label": "invalid",
                "path": "/assets/demo/images/invalid.png",
                "source_shot_id": "shot-2",
                "source_image_path": "/assets/demo/shots/shot-2/frame.png",
                "model_id": "synthetic",
            }],
        })
        self.assertEqual(response.status_code, 422, response.text)
        shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        self.assertNotIn("view_variants", shots[0])


if __name__ == "__main__":
    unittest.main()
