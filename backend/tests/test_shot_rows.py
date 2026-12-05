import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_shot_rows, routes_shots


class ShotRowsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        recipe = {
            "resolved_prompt": "old resolved",
            "resolved_negative_prompt": "bad anatomy",
            "seed": 42,
            "model_id": "synthetic-qwen",
            "params": {"user_prompt": "old prompt", "steps": 25},
            "workflow_hash": "workflow-v1",
            "reference_paths": ["/assets/demo/ref.png"],
            "denoise": 1.0,
        }
        (self.project_dir / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1", "project_id": "demo", "scene_id": "scene-1",
                "name": "开场", "shot_type": "medium", "status": "video_generated",
                "description": "old prompt", "sequence_order": 0,
                "frame_image_path": "/assets/demo/shot-1/frame.png",
                "angle_images": {"front": "/assets/demo/shot-1/front.png"},
                "video_clip_path": "/assets/demo/shot-1/video.mp4",
                "video_takes": [{"id": "take-1", "path": "/assets/demo/shot-1/take.mp4"}],
                "audio_clip_path": "/assets/demo/shot-1/audio.wav",
                "last_frame_path": "/assets/demo/shot-1/last.png",
                "planned_video_duration_seconds": 5.0,
                "generation_recipe": recipe,
            },
            {
                "id": "shot-2", "project_id": "demo", "scene_id": "scene-1",
                "name": "反应", "shot_type": "close_up", "status": "draft",
                "description": "second prompt", "sequence_order": 1,
                "frame_image_path": None, "video_takes": [],
                "generation_recipe": None,
            },
        ], ensure_ascii=False), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_shot_rows.router, prefix="/rows")
        app.include_router(routes_shots.router, prefix="/shots")
        self.client = TestClient(app)
        self.rows_vault_patch = patch.object(routes_shot_rows, "VAULT_DIR", self.vault)
        self.shots_vault_patch = patch.object(routes_shots, "VAULT_DIR", self.vault)
        self.rows_vault_patch.start()
        self.shots_vault_patch.start()
        self.addCleanup(self.rows_vault_patch.stop)
        self.addCleanup(self.shots_vault_patch.stop)
        self.addCleanup(routes_shots._vault_lock_depth.clear)

    def test_bulk_edit_keeps_generated_results_and_persists_row_metadata_by_id(self):
        initial = self.client.get("/rows/demo")
        self.assertEqual(initial.status_code, 200, initial.text)
        self.assertEqual([row["shot"]["id"] for row in initial.json()["rows"]], ["shot-1", "shot-2"])
        self.assertEqual(initial.json()["rows"][0]["source_version"], 1)

        updated = self.client.put("/rows/demo/bulk", json={
            "shot_ids": ["shot-1"],
            "shot_type": "close_up",
            "duration_seconds": 7,
            "prompt": "new prompt",
            "color": "amber",
            "review_status": "needs_changes",
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        row = updated.json()["rows"][0]
        self.assertEqual(row["shot"]["id"], "shot-1")
        self.assertEqual(row["shot"]["shot_type"], "close_up")
        self.assertEqual(row["shot"]["planned_video_duration_seconds"], 7.0)
        self.assertEqual(row["prompt"], "new prompt")
        self.assertEqual(row["color"], "amber")
        self.assertEqual(row["review_status"], "needs_changes")
        self.assertEqual(row["source_version"], 2)

        saved = json.loads((self.project_dir / "shots.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(saved["status"], "video_generated")
        self.assertEqual(saved["frame_image_path"], "/assets/demo/shot-1/frame.png")
        self.assertEqual(saved["video_clip_path"], "/assets/demo/shot-1/video.mp4")
        self.assertEqual(saved["video_takes"][0]["id"], "take-1")
        self.assertEqual(saved["audio_clip_path"], "/assets/demo/shot-1/audio.wav")
        self.assertEqual(saved["last_frame_path"], "/assets/demo/shot-1/last.png")
        self.assertEqual(saved["generation_recipe"]["seed"], 42)
        self.assertEqual(saved["generation_recipe"]["workflow_hash"], "workflow-v1")
        self.assertEqual(saved["generation_recipe"]["params"]["steps"], 25)
        self.assertEqual(saved["generation_recipe"]["params"]["user_prompt"], "new prompt")

        reordered = self.client.put("/shots/demo/reorder", json=["shot-2", "shot-1"])
        self.assertEqual(reordered.status_code, 200, reordered.text)
        after_reorder = self.client.get("/rows/demo")
        self.assertEqual([row["shot"]["id"] for row in after_reorder.json()["rows"]], ["shot-2", "shot-1"])
        moved_row = after_reorder.json()["rows"][1]
        self.assertEqual(moved_row["color"], "amber")
        self.assertEqual(moved_row["review_status"], "needs_changes")
        self.assertEqual(moved_row["source_version"], 2)

    def test_bulk_edit_requires_known_ids_and_a_field(self):
        no_field = self.client.put("/rows/demo/bulk", json={"shot_ids": ["shot-1"]})
        self.assertEqual(no_field.status_code, 422, no_field.text)
        missing = self.client.put("/rows/demo/bulk", json={"shot_ids": ["missing"], "color": "red"})
        self.assertEqual(missing.status_code, 422, missing.text)


if __name__ == "__main__":
    unittest.main()
