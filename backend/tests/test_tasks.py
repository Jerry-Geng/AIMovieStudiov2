import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_tasks
from core.logic.job_ledger import upsert_job


class TaskCenterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name)
        app = FastAPI()
        app.include_router(routes_tasks.router, prefix="/tasks")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.ledger_patch = patch.object(routes_tasks, "LEDGER_DIR", self.ledger)
        self.ledger_patch.start()
        self.addCleanup(self.ledger_patch.stop)

    def _job(self, job_type, job_id, project_id="demo", **kwargs):
        return upsert_job(job_type, job_id, project_id=project_id, root=self.ledger, **kwargs)

    def test_lists_normalized_project_tasks_and_filters_without_private_snapshots(self):
        self._job(
            "scene_queue", "queue-1", status="running",
            request_snapshot={"model_id": "qwen", "shot_id": "shot-1"},
            state={"projectId": "demo", "sceneId": "scene-1", "kind": "frame", "shotIds": ["shot-1", "shot-2"], "completedShotIds": ["shot-1"]},
        )
        self._job(
            "production_node", "run-1", status="failed", error="token=secret-value",
            state={"node_id": "node-1", "node_kind": "image", "progress": 100},
            request_snapshot={"request": {"model_id": "local"}},
        )
        self._job(
            "export", "edl-1", status="succeeded",
            request_snapshot={"format": "edl"}, result_snapshot={"video_clip_count": 2},
        )
        self._job("video", "other-project", project_id="other", status="running")

        response = self.client.get("/tasks/demo")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["project_id"], "demo")
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["active_count"], 1)
        queue = next(item for item in payload["tasks"] if item["job_type"] == "scene_queue")
        self.assertEqual(queue["progress"], 50)
        self.assertEqual(queue["actions"], ["pause"])
        node = next(item for item in payload["tasks"] if item["job_type"] == "production_node")
        self.assertEqual(node["actions"], ["retry"])
        self.assertNotIn("secret-value", node["error"] or "")
        self.assertNotIn("request_snapshot", node)

        filtered = self.client.get("/tasks/demo", params={"job_type": "production_node", "scene_id": "scene-1"})
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.json()["total"], 0)
        self.assertEqual(self.client.get("/tasks/demo", params={"job_type": "export"}).json()["total"], 1)

    def test_rejects_invalid_time_filter_and_unavailable_control(self):
        self._job("export", "xml-1", status="succeeded")
        self.assertEqual(self.client.get("/tasks/demo", params={"updated_after": "not-a-time"}).status_code, 422)
        response = self.client.post("/tasks/demo/export/xml-1/control", json={"action": "retry"})
        self.assertEqual(response.status_code, 409, response.text)


if __name__ == "__main__":
    unittest.main()
