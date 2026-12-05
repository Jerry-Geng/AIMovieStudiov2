import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_shot_groups, routes_storyboards


class ShotGroupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        (self.project_dir / "scenes.json").write_text(json.dumps([
            {"id": "scene-1", "sequence_order": 0},
            {"id": "scene-2", "sequence_order": 1},
        ]), encoding="utf-8")
        (self.project_dir / "shots.json").write_text(json.dumps([
            {"id": "shot-1", "project_id": "demo", "scene_id": "scene-1", "name": "开场", "sequence_order": 0, "frame_image_path": "/assets/demo/shot-1.png"},
            {"id": "shot-2", "project_id": "demo", "scene_id": "scene-2", "name": "特写", "sequence_order": 0, "frame_image_path": "/assets/demo/shot-2.png"},
            {"id": "shot-3", "project_id": "demo", "scene_id": "scene-1", "name": "收尾", "sequence_order": 1, "frame_image_path": "/assets/demo/shot-3.png"},
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_storyboards.router, prefix="/storyboards")
        app.include_router(routes_shot_groups.router, prefix="/groups")
        self.client = TestClient(app)
        self.shot_vault_patch = patch.object(routes_shot_groups, "VAULT_DIR", self.vault)
        self.storyboard_vault_patch = patch.object(routes_storyboards, "VAULT_DIR", self.vault)
        self.shot_vault_patch.start()
        self.storyboard_vault_patch.start()
        self.addCleanup(self.shot_vault_patch.stop)
        self.addCleanup(self.storyboard_vault_patch.stop)
        self.addCleanup(routes_shot_groups._GROUP_LOCKS.clear)

    def _put_storyboard(self):
        initial = self.client.get("/storyboards/demo?layout_size=9").json()
        cells = initial["cells"]
        cells[0]["shot_id"] = "shot-2"
        cells[1]["shot_id"] = "shot-1"
        cells[2]["shot_id"] = "shot-1"
        response = self.client.put("/storyboards/demo", json={
            "layout_size": 9,
            "expected_revision": 0,
            "cells": cells,
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_create_from_images_and_persist_order_and_batch_rename(self):
        created = self.client.post("/groups/demo", json={
            "name": "手工图片组",
            "items": [
                {"image_path": "/assets/demo/a.png", "name": "A"},
                {"image_path": "/assets/demo/b.png", "name": "B"},
            ],
        })
        self.assertEqual(created.status_code, 201, created.text)
        group = created.json()
        self.assertEqual(group["source"], "images")
        self.assertEqual([item["name"] for item in group["items"]], ["A", "B"])
        item_ids = [item["id"] for item in group["items"]]
        updated = self.client.put(f"/groups/demo/{group['id']}", json={
            "name": "重命名图片组",
            "ordered_item_ids": list(reversed(item_ids)),
            "item_names": {item_ids[0]: "A·重命名", item_ids[1]: "B·重命名"},
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["name"], "重命名图片组")
        self.assertEqual([item["id"] for item in updated.json()["items"]], list(reversed(item_ids)))
        self.assertEqual(self.client.get("/groups/demo").json()[0]["name"], "重命名图片组")

        invalid = self.client.post("/groups/demo", json={"items": [{"shot_id": "missing"}]})
        self.assertEqual(invalid.status_code, 422, invalid.text)

    def test_storyboard_split_keeps_duplicate_mapping_and_batch_submission(self):
        self._put_storyboard()
        created = self.client.post("/groups/demo/from-storyboard", json={
            "name": "9格切分组",
            "layout_size": 9,
        })
        self.assertEqual(created.status_code, 201, created.text)
        group = created.json()
        self.assertEqual(group["source"], "storyboard")
        self.assertEqual(group["source_layout_size"], 9)
        self.assertEqual([item["shot_id"] for item in group["items"]], ["shot-2", "shot-1", "shot-1"])
        self.assertEqual([item["source_slot_id"] for item in group["items"]], ["slot-01", "slot-02", "slot-03"])

        sorted_group = self.client.post(f"/groups/demo/{group['id']}/sort", json={"mode": "scene"})
        self.assertEqual(sorted_group.status_code, 200, sorted_group.text)
        self.assertEqual([item["shot_id"] for item in sorted_group.json()["items"]], ["shot-1", "shot-1", "shot-2"])

        fake_queue = AsyncMock(return_value={"state": {"batchId": "queue-batch-1"}, "currentQueue": None})
        with patch.object(routes_shot_groups.routes_queues, "start_project_queue", new=fake_queue):
            submitted = self.client.post(f"/groups/demo/{group['id']}/batch-video", json={
                "model_id": "synthetic-video",
                "duration_seconds": 5,
                "resolution": "native",
            })
        self.assertEqual(submitted.status_code, 202, submitted.text)
        request = fake_queue.await_args.args
        self.assertEqual(request[:2], ("demo", "video"))
        self.assertEqual(request[2]["scenes"], [
            {"sceneId": "scene-1", "shotIds": ["shot-1"]},
            {"sceneId": "scene-2", "shotIds": ["shot-2"]},
        ])
        self.assertEqual(submitted.json()["group"]["submissions"][0]["queue_batch_id"], "queue-batch-1")
        self.assertEqual(len(self.client.get("/groups/demo").json()[0]["submissions"]), 1)

        empty_image_group = self.client.post("/groups/demo", json={
            "items": [{"image_path": "/assets/demo/only-image.png"}],
        }).json()
        rejected = self.client.post(f"/groups/demo/{empty_image_group['id']}/batch-video", json={
            "model_id": "synthetic-video",
        })
        self.assertEqual(rejected.status_code, 422, rejected.text)


if __name__ == "__main__":
    unittest.main()
