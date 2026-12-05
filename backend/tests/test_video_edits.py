import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_video_edits


class VideoEditsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        self.source_path = "/assets/film/shots/shot-1/source.mp4"
        self.replacement_path = "/assets/film/shots/shot-1/retake.mp4"
        self.shots = [{
            "id": "shot-1",
            "name": "Opening",
            "video_clip_path": self.source_path,
            "status": "video_generated",
            "video_takes": [{
                "id": "take-source",
                "path": self.source_path,
                "prompt": "A person walks through a quiet room",
                "model_id": "source",
                "selected": True,
            }],
        }]
        self.timeline = {
            "projectId": "film",
            "fps": 24,
            "videoTracks": [{"id": "v1", "clips": [{
                "id": "clip-1",
                "sourceId": "shot-1_take-source",
                "sourceUrl": self.source_path,
                "startTime": 3,
                "trimInSeconds": 0.5,
                "trimOutSeconds": 4.5,
                "groupId": "group-1",
            }]}],
            "audioTracks": [],
        }
        (self.project / "shots.json").write_text(json.dumps(self.shots), encoding="utf-8")
        (self.project / "timeline.json").write_text(json.dumps(self.timeline), encoding="utf-8")
        self.vault_patch = patch.object(routes_video_edits, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        app = FastAPI()
        app.include_router(routes_video_edits.router, prefix="/edits")
        self.client = TestClient(app)
        self.addCleanup(self.temp_dir.cleanup)

    def _create_request(self, **overrides):
        payload = {
            "source_take_id": "take-source",
            "scope": "region",
            "instruction": "修正右侧手部动作，保持人物和镜头连续",
            "start_seconds": 1.0,
            "end_seconds": 2.5,
            "model_id": "test-video",
            "region": {"x": 0.5, "y": 0.2, "width": 0.4, "height": 0.6},
        }
        payload.update(overrides)
        return self.client.post("/edits/film/shot-1/edit-requests", json=payload)

    def test_create_compiles_scope_and_persists_submission(self):
        fake = AsyncMock(return_value={"status": "in_queue", "job_id": "job-1", "take_id": "retake-1"})
        with patch.object(routes_video_edits, "generate_retake", fake):
            response = self._create_request()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "submitted")
        self.assertEqual(body["job_id"], "job-1")
        self.assertIn("normalized region", body["compiled_prompt"])
        self.assertIn("修正右侧手部动作", body["compiled_prompt"])
        fake.assert_awaited_once()
        saved = json.loads((self.project / "video_edit_requests.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["requests"][0]["replacement_take_id"], "retake-1")

    def test_create_requires_source_take_to_be_active(self):
        changed = self.shots[0].copy()
        changed["video_clip_path"] = "/assets/film/shots/shot-1/other.mp4"
        (self.project / "shots.json").write_text(json.dumps([changed]), encoding="utf-8")
        response = self._create_request(scope="visual", region=None)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("source take", response.json()["detail"])

    def test_accept_replaces_following_timeline_and_rollback_restores_source(self):
        fake = AsyncMock(return_value={"status": "in_queue", "job_id": "job-2", "take_id": "retake-2"})
        with patch.object(routes_video_edits, "generate_retake", fake):
            created = self._create_request(scope="visual", region=None)
        request_id = created.json()["id"]

        shots = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))
        shots[0]["video_takes"].append({
            "id": "retake-2",
            "path": self.replacement_path,
            "prompt": "edited",
            "model_id": "test-video",
            "selected": False,
        })
        (self.project / "shots.json").write_text(json.dumps(shots), encoding="utf-8")
        listed = self.client.get("/edits/film/shot-1/edit-requests")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["requests"][0]["status"], "completed")

        accepted = self.client.post(f"/edits/film/shot-1/edit-requests/{request_id}/accept", json={"replace_timeline": True})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["timeline"]["updated_clip_ids"], ["clip-1"])
        changed_timeline = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))
        clip = changed_timeline["videoTracks"][0]["clips"][0]
        self.assertEqual(clip["sourceUrl"], self.replacement_path)
        self.assertEqual(clip["startTime"], 3)

        rolled_back = self.client.post(f"/edits/film/shot-1/edit-requests/{request_id}/rollback")
        self.assertEqual(rolled_back.status_code, 200, rolled_back.text)
        self.assertEqual(rolled_back.json()["status"], "rolled_back")
        restored = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))
        restored_clip = restored["videoTracks"][0]["clips"][0]
        self.assertEqual(restored_clip["sourceUrl"], self.source_path)
        final_shots = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))
        self.assertEqual(final_shots[0]["video_clip_path"], self.source_path)
        self.assertTrue(final_shots[0]["video_takes"][0]["selected"])

    def test_reject_does_not_mutate_timeline(self):
        fake = AsyncMock(return_value={"status": "in_queue", "job_id": "job-3", "take_id": "retake-3"})
        with patch.object(routes_video_edits, "generate_retake", fake):
            created = self._create_request(scope="environment", region=None)
        request_id = created.json()["id"]
        before = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))
        rejected = self.client.post(f"/edits/film/shot-1/edit-requests/{request_id}/reject")
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        self.assertEqual(json.loads((self.project / "timeline.json").read_text(encoding="utf-8")), before)


if __name__ == "__main__":
    unittest.main()
