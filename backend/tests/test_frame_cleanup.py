import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.drivers.base import GenerationStatus, ImageGenerationResponse
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_frame_cleanup


class FrameCleanupTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        self.source_path = "/assets/film/shots/shot-1/first.png"
        self.preview_path = "/assets/film/images/clean.png"
        self.shots = [{
            "id": "shot-1",
            "name": "Opening",
            "frame_image_path": self.source_path,
            "frame_revision": 3,
            "status": "frame_generated",
            "generation_recipe": {"params": {"frame_revision": 3, "width": 1024, "height": 768}},
        }]
        self.timeline = {
            "projectId": "film",
            "videoTracks": [{"id": "v1", "clips": [{
                "id": "frame-clip",
                "sourceId": "storyboard:shot-1",
                "sourceUrl": self.source_path,
                "startTime": 0,
                "trimInSeconds": 0,
            }]}],
            "audioTracks": [],
        }
        (self.project / "shots.json").write_text(json.dumps(self.shots), encoding="utf-8")
        (self.project / "timeline.json").write_text(json.dumps(self.timeline), encoding="utf-8")
        self.vault_patch = patch.object(routes_frame_cleanup, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.generated_requests = []

        async def generate(request):
            self.generated_requests.append(request)
            return ImageGenerationResponse(job_id="cleanup-job", status=GenerationStatus.IN_QUEUE)

        async def check_status(job_id):
            return ImageGenerationResponse(
                job_id=job_id,
                status=GenerationStatus.COMPLETED,
                image_urls=["https://provider.invalid/clean.png"],
            )

        self.driver = SimpleNamespace(generate=generate, check_status=check_status)
        app = FastAPI()
        app.include_router(routes_frame_cleanup.router, prefix="/cleanup")
        self.client = TestClient(app)
        self.addCleanup(self.temp_dir.cleanup)

    def _create(self):
        return self.client.post("/cleanup/film/shot-1/cleanup-requests", json={
            "kind": "subtitle",
            "instruction": "移除右下角烧录字幕",
            "auto_detect": True,
            "region": {"x": 0.55, "y": 0.7, "width": 0.4, "height": 0.25},
            "model_id": "synthetic-edit",
            "source_frame_path": self.source_path,
            "source_frame_version": 3,
        })

    def test_create_and_poll_keep_current_frame_untouched_until_accept(self):
        with patch.object(routes_frame_cleanup, "get_image_driver", return_value=self.driver):
            created = self._create()
            self.assertEqual(created.status_code, 200, created.text)
            request = created.json()["request"]
            self.assertEqual(request["status"], "submitted")
            self.assertIn("Automatically locate", request["compiled_prompt"])
            self.assertIn("normalized region", request["compiled_prompt"])
            self.assertEqual(self.generated_requests[0].reference_image_paths, [self.source_path])
            current = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))[0]
            self.assertEqual(current["frame_image_path"], self.source_path)

            polled = self.client.get(f"/cleanup/film/shot-1/cleanup-requests/{request['id']}")
            self.assertEqual(polled.status_code, 200, polled.text)
            self.assertEqual(polled.json()["request"]["status"], "completed")

    def test_accept_records_frame_version_and_timeline_reference_then_rolls_back(self):
        with patch.object(routes_frame_cleanup, "get_image_driver", return_value=self.driver):
            request_id = self._create().json()["request"]["id"]
            self.client.get(f"/cleanup/film/shot-1/cleanup-requests/{request_id}")
        image_dir = self.project / "images"
        image_dir.mkdir()
        (image_dir / "clean.png").write_bytes(b"synthetic preview")
        registered = self.client.post(f"/cleanup/film/shot-1/cleanup-requests/{request_id}/preview", json={"preview_path": self.preview_path})
        self.assertEqual(registered.status_code, 200, registered.text)

        accepted = self.client.post(f"/cleanup/film/shot-1/cleanup-requests/{request_id}/accept", json={"replace_timeline": True})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["timeline"]["updated_clip_ids"], ["frame-clip"])
        changed_shot = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(changed_shot["frame_image_path"], self.preview_path)
        self.assertEqual(changed_shot["frame_revision"], 4)
        self.assertTrue(changed_shot["frame_versions"][-1]["active"])
        changed_clip = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))["videoTracks"][0]["clips"][0]
        self.assertEqual(changed_clip["sourceUrl"], self.preview_path)
        self.assertEqual(changed_clip["frameVersion"], 4)

        rolled_back = self.client.post(f"/cleanup/film/shot-1/cleanup-requests/{request_id}/rollback")
        self.assertEqual(rolled_back.status_code, 200, rolled_back.text)
        restored_shot = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(restored_shot["frame_image_path"], self.source_path)
        self.assertEqual(restored_shot["frame_revision"], 3)
        self.assertTrue(restored_shot["frame_versions"][0]["active"])
        restored_clip = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))["videoTracks"][0]["clips"][0]
        self.assertEqual(restored_clip["sourceUrl"], self.source_path)
        self.assertEqual(restored_clip["sourceId"], "storyboard:shot-1")

    def test_stale_frame_is_rejected_and_reject_does_not_mutate_source(self):
        changed = json.loads(json.dumps(self.shots))
        changed[0]["frame_revision"] = 4
        (self.project / "shots.json").write_text(json.dumps(changed), encoding="utf-8")
        with patch.object(routes_frame_cleanup, "get_image_driver", return_value=self.driver):
            stale = self._create()
        self.assertEqual(stale.status_code, 409, stale.text)

        (self.project / "shots.json").write_text(json.dumps(self.shots), encoding="utf-8")
        with patch.object(routes_frame_cleanup, "get_image_driver", return_value=self.driver):
            request_id = self._create().json()["request"]["id"]
        before = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))
        rejected = self.client.post(f"/cleanup/film/shot-1/cleanup-requests/{request_id}/reject")
        self.assertEqual(rejected.status_code, 200, rejected.text)
        after = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
