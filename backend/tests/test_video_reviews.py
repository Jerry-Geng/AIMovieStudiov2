import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_video_reviews


class VideoReviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "videos").mkdir()
        (project / "videos" / "uploaded.mp4").write_bytes(b"synthetic video")
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1",
                "name": "办公室镜头",
                "video_clip_path": "/assets/demo/shots/shot-1/take_source.mp4",
                "video_takes": [
                    {
                        "id": "take-source",
                        "path": "/assets/demo/shots/shot-1/take_source.mp4",
                        "model_id": "synthetic-video",
                        "prompt": "Ada walks through the office",
                        "selected": True,
                    },
                    {
                        "id": "take-retake",
                        "path": "/assets/demo/shots/shot-1/take_retake.mp4",
                        "model_id": "synthetic-video",
                        "retake_of": "/assets/demo/shots/shot-1/take_source.mp4",
                        "retake_range": [1.0, 2.5],
                        "selected": False,
                    },
                ],
            },
        ]), encoding="utf-8")
        (project / "timeline.json").write_text(json.dumps({
            "projectId": "demo",
            "fps": 24,
            "videoTracks": [{"id": "v1", "type": "video", "clips": [
                {
                    "id": "clip-video",
                    "sourceType": "shot",
                    "sourceId": "shot-1_take-source",
                    "sourceUrl": "/assets/demo/shots/shot-1/take_source.mp4",
                    "startTime": 8.5,
                    "trimInSeconds": 0.25,
                    "trimOutSeconds": 4.75,
                    "groupId": "grp-1",
                    "followShotTake": True,
                },
                {
                    "id": "clip-pinned",
                    "sourceType": "shot",
                    "sourceId": "shot-1_take-source",
                    "sourceUrl": "/assets/demo/shots/shot-1/take_source.mp4",
                    "startTime": 20,
                    "trimInSeconds": 0,
                    "trimOutSeconds": 3,
                    "groupId": "grp-2",
                    "followShotTake": False,
                },
            ]}],
            "audioTracks": [{"id": "a1", "type": "audio", "clips": [{
                "id": "clip-audio",
                "sourceType": "shot",
                "sourceId": "shot-1_take-source",
                "sourceUrl": "/assets/demo/shots/shot-1/take_source.mp4",
                "startTime": 8.5,
                "trimInSeconds": 0.25,
                "trimOutSeconds": 4.75,
                "groupId": "grp-1",
                "followShotTake": True,
            }]}],
        }), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_video_reviews.router, prefix="/reviews")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_video_reviews, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_markers_compile_prompt_and_keep_source_metadata(self):
        saved = self.client.post("/reviews/demo/shot-1/reviews", json={
            "take_id": "take-source",
            "source_path": "/assets/demo/shots/shot-1/take_source.mp4",
            "markers": [{
                "frame_index": 36,
                "time_seconds": 1.5,
                "category": "hands",
                "note": "Fix the hand pose",
            }],
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        review = saved.json()
        self.assertEqual(review["revision"], 1)
        self.assertEqual(review["markers"][0]["frame_index"], 36)

        prompt = self.client.post("/reviews/demo/shot-1/prompt", json={"review_id": review["id"]})
        self.assertEqual(prompt.status_code, 200, prompt.text)
        self.assertIn("Fix the hand pose", prompt.json()["prompt"])
        self.assertIn("Keep the start and end frames continuous", prompt.json()["prompt"])

    def test_retake_commit_replaces_following_clips_and_preserves_position(self):
        saved = self.client.post("/reviews/demo/shot-1/reviews", json={
            "take_id": "take-source",
            "source_path": "/assets/demo/shots/shot-1/take_source.mp4",
            "markers": [{"frame_index": 24, "time_seconds": 1.0, "note": "Fix continuity"}],
        })
        review_id = saved.json()["id"]
        committed = self.client.post("/reviews/demo/shot-1/commit-retake", json={
            "review_id": review_id,
            "take_id": "take-retake",
        })
        self.assertEqual(committed.status_code, 200, committed.text)
        self.assertEqual(set(committed.json()["timeline"]["updated_clip_ids"]), {"clip-video", "clip-audio"})
        preserved = committed.json()["timeline"]["preserved_clip_fields"]["clip-video"]
        self.assertEqual(preserved["startTime"], 8.5)
        self.assertEqual(preserved["trimInSeconds"], 0.25)
        timeline = json.loads((self.vault / "demo" / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(timeline["videoTracks"][0]["clips"][0]["sourceUrl"], "/assets/demo/shots/shot-1/take_retake.mp4")
        self.assertEqual(timeline["videoTracks"][0]["clips"][1]["sourceUrl"], "/assets/demo/shots/shot-1/take_source.mp4")
        self.assertEqual(committed.json()["source_relation"]["source_take_id"], "take-source")

    def test_uploaded_source_is_registered_as_a_take_without_reading_content(self):
        response = self.client.post("/reviews/demo/shot-1/source", json={
            "source_path": "/assets/demo/videos/uploaded.mp4",
            "name": "Uploaded review source",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["take_id"].startswith("uploaded_"))
        shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        shot = shots[0]
        self.assertEqual(shot["video_clip_path"], "/assets/demo/videos/uploaded.mp4")
        self.assertEqual(shot["video_takes"][-1]["model_id"], "uploaded")
        self.assertTrue(shot["video_takes"][-1]["selected"])


if __name__ == "__main__":
    unittest.main()
