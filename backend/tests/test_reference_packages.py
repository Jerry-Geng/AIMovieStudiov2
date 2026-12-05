import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_reference_packages, routes_shots
from core.drivers.base import DriverCategory, DriverInfo


class ReferencePackageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "shots.json").write_text(json.dumps([
            {"id": "shot-1", "project_id": "demo", "name": "开场", "sequence_order": 0},
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_reference_packages.router, prefix="/packages")
        self.client = TestClient(app)
        self.package_vault_patch = patch.object(routes_reference_packages, "VAULT_DIR", self.vault)
        self.shot_vault_patch = patch.object(routes_shots, "VAULT_DIR", self.vault)
        self.package_vault_patch.start()
        self.shot_vault_patch.start()
        self.addCleanup(self.package_vault_patch.stop)
        self.addCleanup(self.shot_vault_patch.stop)
        self.addCleanup(routes_shots._vault_lock_depth.clear)

        self.image_info = DriverInfo(
            driver_id="synthetic-image", display_name="Synthetic Image", category=DriverCategory.LOCAL,
            supported_features=["image_to_image", "multi_reference"], max_reference_images=2,
            max_reference_videos=0, max_total_references=3,
        )
        self.video_info = DriverInfo(
            driver_id="synthetic-video", display_name="Synthetic Video", category=DriverCategory.LOCAL,
            supported_features=["reference_to_video"], max_reference_images=2,
            max_reference_videos=1, max_total_references=4,
        )
        self.image_driver = SimpleNamespace(get_info=lambda: self.image_info)
        self.video_driver = SimpleNamespace(get_info=lambda: self.video_info)

    def test_ordered_package_persists_and_validates_image_and_video_limits(self):
        entries = [
            {"id": "character-1", "kind": "character", "path": "/assets/demo/character.png", "label": "主角"},
            {"id": "location-1", "kind": "location", "path": "/assets/demo/location.png", "label": "地点"},
            {"id": "first-1", "kind": "first_frame", "path": "/assets/demo/first.png", "label": "首帧"},
            {"id": "motion-1", "kind": "motion", "media_type": "video", "path": "/assets/demo/motion.mp4", "label": "运动"},
        ]
        with patch.object(routes_reference_packages, "get_image_driver", return_value=self.image_driver), \
             patch.object(routes_reference_packages, "get_video_driver", return_value=self.video_driver):
            saved = self.client.put("/packages/demo/shot-1", json={"entries": entries, "expected_revision": 0})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["revision"], 1)
            self.assertEqual([entry["id"] for entry in saved.json()["entries"]], [item["id"] for item in entries])
            self.assertEqual(saved.json()["resolved"]["first_frame_path"], "/assets/demo/first.png")

            image_check = self.client.post("/packages/demo/shot-1/validate", json={
                "driver_id": "synthetic-image", "operation": "image",
            })
            self.assertEqual(image_check.status_code, 200, image_check.text)
            self.assertFalse(image_check.json()["validation"]["valid"])
            self.assertTrue(any("运动视频" in message for message in image_check.json()["validation"]["errors"]))

            video_check = self.client.post("/packages/demo/shot-1/validate", json={
                "driver_id": "synthetic-video", "operation": "video",
            })
            self.assertEqual(video_check.status_code, 200, video_check.text)
            self.assertTrue(video_check.json()["validation"]["valid"])
            self.assertEqual(video_check.json()["validation"]["counts"]["video_references"], 1)

            loaded = self.client.get("/packages/demo/shot-1")
            self.assertEqual(loaded.json()["revision"], 1)
            self.assertEqual(loaded.json()["entries"][2]["kind"], "first_frame")

    def test_conflict_and_media_kind_validation_are_rejected(self):
        stale = self.client.put("/packages/demo/shot-1", json={
            "entries": [{"kind": "character", "path": "/assets/demo/a.png"}],
            "expected_revision": 1,
        })
        self.assertEqual(stale.status_code, 409, stale.text)

        invalid_motion = self.client.put("/packages/demo/shot-1", json={
            "entries": [{"kind": "motion", "media_type": "image", "path": "/assets/demo/motion.png"}],
        })
        self.assertEqual(invalid_motion.status_code, 422, invalid_motion.text)


if __name__ == "__main__":
    unittest.main()
