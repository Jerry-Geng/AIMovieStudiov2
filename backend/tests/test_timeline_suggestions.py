import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_timeline_suggestions


class TimelineSuggestionsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        self.state = self.root / "suggestions"
        self.timeline = {
            "projectId": "film",
            "fps": 24,
            "format": {"aspectRatio": "16:9", "width": 1920, "height": 1080},
            "videoTracks": [{"id": "v1", "name": "V1", "type": "video", "clips": [
                {"id": "c1", "sourceUrl": "/assets/film/one.mp4", "startTime": 0, "mediaDurationSeconds": 4, "sceneId": "s1"},
                {"id": "c2", "sourceUrl": "/assets/film/two.mp4", "startTime": 5, "mediaDurationSeconds": 10, "sceneId": "s1"},
                {"id": "c3", "sourceUrl": "/assets/film/three.mp4", "startTime": 16, "mediaDurationSeconds": 2, "sceneId": "s2"},
            ]}],
            "audioTracks": [{"id": "a1", "name": "A1", "type": "audio", "clips": [
                {"id": "music", "startTime": 0, "mediaDurationSeconds": 20, "beatMarkers": [5.1, 15]},
            ]}],
            "subtitleTracks": [{"id": "sub", "enabled": True, "cues": [
                {"startTime": 5.5, "endTime": 6.5, "text": "dialogue"},
            ]}],
        }
        (self.project / "timeline.json").write_text(json.dumps(self.timeline, ensure_ascii=False), encoding="utf-8")
        routes_timeline_suggestions._PROJECT_LOCKS.clear()
        patches = [
            patch.object(routes_timeline_suggestions, "VAULT_DIR", self.vault),
            patch.object(routes_timeline_suggestions, "STATE_DIR", self.state),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        app = FastAPI()
        app.include_router(routes_timeline_suggestions.router, prefix="/suggestions")
        self.client = TestClient(app)
        self.addCleanup(self.temp_dir.cleanup)

    def test_analyze_returns_reviewable_operations_without_mutating_timeline(self):
        before = copy.deepcopy(self.timeline)
        response = self.client.post("/suggestions/film/analyze", json={
            "timeline": self.timeline,
            "beatMarkers": [{"time": 5.1, "strength": 1}],
            "options": {"maxShotDuration": 8, "gapThreshold": 0.2, "beatToleranceSeconds": 0.2},
        })
        self.assertEqual(response.status_code, 201, response.text)
        suggestion = response.json()
        self.assertEqual(suggestion["status"], "proposed")
        self.assertGreaterEqual(suggestion["metrics"]["dialogue_cue_count"], 1)
        self.assertGreaterEqual(suggestion["metrics"]["long_shot_count"], 1)
        self.assertGreaterEqual(len(suggestion["operations"]), 2)
        self.assertTrue(all(operation["before"] != operation["after"] for operation in suggestion["operations"]))
        self.assertEqual(json.loads((self.project / "timeline.json").read_text(encoding="utf-8")), before)

    def test_apply_requires_explicit_patch_and_updates_timeline(self):
        analyzed = self.client.post("/suggestions/film/analyze", json={"timeline": self.timeline}).json()
        self.assertEqual(self.client.get("/suggestions/film").json()["suggestions"][0]["id"], analyzed["id"])
        operation = analyzed["operations"][0]
        applied = self.client.post(f"/suggestions/film/{analyzed['id']}/apply", json={
            "operationIds": [operation["id"]],
            "expectedBaseHash": analyzed["base_hash"],
        })
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["applied_operation_ids"], [operation["id"]])
        changed = applied.json()["timeline"]["videoTracks"][0]["clips"]
        target = next(clip for clip in changed if clip["id"] == operation["clipId"])
        self.assertEqual(target["startTime"], operation["after"]["startTime"])
        self.assertEqual(applied.json()["suggestion"]["status"], "applied")

    def test_apply_rejects_stale_timeline(self):
        analyzed = self.client.post("/suggestions/film/analyze", json={"timeline": self.timeline}).json()
        current = copy.deepcopy(self.timeline)
        current["videoTracks"][0]["clips"][0]["startTime"] = 0.25
        (self.project / "timeline.json").write_text(json.dumps(current), encoding="utf-8")
        applied = self.client.post(f"/suggestions/film/{analyzed['id']}/apply", json={})
        self.assertEqual(applied.status_code, 409, applied.text)
        self.assertIn("changed", applied.json()["detail"])

    def test_reject_persists_status_and_can_be_filtered(self):
        analyzed = self.client.post("/suggestions/film/analyze", json={"timeline": self.timeline}).json()
        rejected = self.client.post(f"/suggestions/film/{analyzed['id']}/reject")
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        listed = self.client.get("/suggestions/film", params={"status": "rejected"})
        self.assertEqual([item["id"] for item in listed.json()["suggestions"]], [analyzed["id"]])
