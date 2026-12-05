import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_usage
from core.logic.job_ledger import upsert_job
from core.request_context import reset_actor, set_actor


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "scenes.json").write_text(json.dumps([{"id": "scene-1", "name": "开场"}]), encoding="utf-8")
        (self.project / "shots.json").write_text(json.dumps([{"id": "shot-1", "scene_id": "scene-1"}]), encoding="utf-8")
        (self.project / "project.json").write_text(json.dumps({"name": "Film"}), encoding="utf-8")
        (self.project / "frame.png").write_bytes(b"synthetic-frame")
        (self.project / ".sync" / "mapping" / "scans").mkdir(parents=True)
        (self.project / ".sync" / "mapping" / "scans" / "scan.json").write_text("should not count", encoding="utf-8")
        (self.project / ".history" / "snapshots").mkdir(parents=True)
        self.ledger = self.root / "ledger"
        self.usage_patch = patch.object(routes_usage, "VAULT_DIR", self.vault)
        self.ledger_patch = patch.object(routes_usage, "LEDGER_DIR", self.ledger)
        self.usage_patch.start()
        self.ledger_patch.start()
        self.addCleanup(self.ledger_patch.stop)
        self.addCleanup(self.usage_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

        app = FastAPI()
        app.include_router(routes_usage.router, prefix="/api/usage")
        self.client = TestClient(app)

    @staticmethod
    def estimate(model_id, modality, cost=None):
        return {
            "model_id": model_id,
            "display_name": model_id,
            "modality": modality,
            "estimated_wall_seconds": 10,
            "estimated_compute_seconds": 8,
            "estimated_vram_gb": 20,
            "estimated_cost": cost,
            "cost_currency": "USD" if cost is not None else None,
        }

    def test_usage_rollup_groups_jobs_and_storage_without_media_reads(self):
        actor_token = set_actor({"id": "u-1", "username": "导演"})
        try:
            upsert_job(
                "image", "image-1", project_id="film", status="completed",
                request_snapshot={
                    "shot_id": "shot-1", "model_id": "model-image",
                    "resource_estimate": self.estimate("model-image", "image", 0.2),
                },
                result_snapshot={"metadata": {"resource_actual": {
                    "elapsed_seconds": 2.5, "compute_seconds": 3, "peak_vram_gb": 11, "output_count": 1,
                }}},
                root=self.ledger,
            )
        finally:
            reset_actor(actor_token)
        upsert_job(
            "scene_queue", "queue-1", project_id="film", status="failed",
            request_snapshot={
                "sceneId": "scene-1", "kind": "video", "modelId": "model-video",
                "resource_estimate": self.estimate("model-video", "video"),
            },
            root=self.ledger,
        )

        response = self.client.get("/api/usage/film")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["totals"]["jobs"], 2)
        self.assertEqual(payload["totals"]["completed"], 1)
        self.assertEqual(payload["totals"]["failed"], 1)
        self.assertEqual(payload["totals"]["actual_compute_seconds"], 3)
        self.assertEqual(payload["totals"]["estimated_cost"], 0.2)
        self.assertEqual(payload["by_model"][0]["id"], "model-image")
        self.assertEqual({item["username"] for item in payload["by_user"]}, {"导演", "Local User"})
        scene = next(item for item in payload["by_scene"] if item["id"] == "scene-1")
        self.assertEqual(scene["label"], "开场")
        shot = next(item for item in payload["by_shot"] if item["id"] == "shot-1")
        self.assertEqual(shot["jobs"], 1)
        self.assertEqual(payload["task_count"], 2)
        self.assertEqual(payload["storage"]["media_content_policy"], "metadata_only_stat")
        self.assertEqual(sum(item["bytes"] for item in payload["storage"]["by_category"]), payload["storage"]["bytes"])
        self.assertFalse(any(item["extension"] == ".json" and item["bytes"] == len("should not count") for item in payload["storage"]["by_extension"]))

    def test_task_limit_and_storage_switch(self):
        for index in range(3):
            upsert_job("image", f"job-{index}", project_id="film", status="completed", root=self.ledger)
        response = self.client.get("/api/usage/film?task_limit=2&include_storage=false")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["tasks"]), 2)
        self.assertNotIn("storage", response.json())

    def test_missing_project_is_rejected(self):
        response = self.client.get("/api/usage/missing")
        self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()
