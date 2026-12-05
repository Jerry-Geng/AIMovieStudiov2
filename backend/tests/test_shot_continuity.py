import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_shot_continuity


class ShotContinuityAnalysisTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "scenes.json").write_text(json.dumps([
            {
                "id": "scene-1",
                "name": "办公室",
                "sequence_order": 0,
                "screenplay_location": "办公室",
                "time_of_day": "day",
                "mood": "calm",
                "lighting": "soft window light",
            },
            {"id": "scene-2", "name": "街道", "sequence_order": 1, "screenplay_location": "街道"},
        ]), encoding="utf-8")
        (project / "assets.json").write_text(json.dumps([
            {"id": "ada", "name": "Ada", "type": "character"},
            {"id": "mira", "name": "Mira", "type": "character"},
        ]), encoding="utf-8")
        (self.vault / "world_cards.json").write_text(json.dumps({"cards": [
            {
                "id": "ada-card",
                "kind": "character",
                "name": "Ada",
                "linked_asset_id": "ada",
                "wardrobe_states": [{"name": "field", "description": "coat"}],
            },
        ]}), encoding="utf-8")
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1",
                "scene_id": "scene-1",
                "name": "办公室双人镜头",
                "sequence_order": 0,
                "assets": [
                    {"asset_id": "ada", "asset_name": "Ada", "asset_type": "character", "wardrobe_state": "field"},
                    {"asset_id": "mira", "asset_name": "Mira", "asset_type": "character"},
                ],
                "generation_recipe": {"params": {
                    "width": 1920, "height": 1080, "horizontal_angle": 0,
                    "camera_movement": {"preset": "pan_left"},
                }},
            },
            {
                "id": "shot-2",
                "scene_id": "scene-1",
                "name": "办公室近景",
                "sequence_order": 1,
                "assets": [
                    {"asset_id": "ada", "asset_name": "Ada", "asset_type": "character", "wardrobe_state": "formal"},
                ],
                "generation_recipe": {"params": {
                    "width": 1080, "height": 1920, "horizontal_angle": 180,
                    "lighting": "hard neon light",
                    "camera_movement": {"preset": "pan_right"},
                }},
            },
            {
                "id": "shot-3",
                "scene_id": "scene-2",
                "name": "街道镜头",
                "sequence_order": 0,
                "assets": [],
                "generation_recipe": {"params": {"width": 1080, "height": 1920}},
            },
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_shot_continuity.router, prefix="/continuity")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_shot_continuity, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_adjacent_pair_locates_structured_changes_and_suggestions(self):
        response = self.client.post("/continuity/demo/analyze", json={})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["checked_count"], 3)
        self.assertEqual(payload["pair_count"], 2)
        first = payload["pairs"][0]
        self.assertEqual(first["previous"]["shot_id"], "shot-1")
        self.assertEqual(first["current"]["shot_id"], "shot-2")
        codes = {issue["code"] for issue in first["issues"]}
        self.assertTrue({
            "characters_changed",
            "wardrobe_changed",
            "lighting_changed",
            "gaze_axis_jump",
            "motion_direction_reversed",
            "framing_aspect_changed",
        } <= codes)
        issue = next(issue for issue in first["issues"] if issue["code"] == "wardrobe_changed")
        self.assertEqual(issue["previous_shot_id"], "shot-1")
        self.assertEqual(issue["current_shot_id"], "shot-2")
        self.assertTrue(issue["suggestions"])
        self.assertEqual(payload["pairs"][1]["issues"], [])

    def test_explicit_selection_and_missing_shot_are_validated(self):
        selected = self.client.post("/continuity/demo/analyze", json={"shot_ids": ["shot-3"]})
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["pair_count"], 0)
        missing = self.client.post("/continuity/demo/analyze", json={"shot_ids": ["unknown"]})
        self.assertEqual(missing.status_code, 404, missing.text)


if __name__ == "__main__":
    unittest.main()
