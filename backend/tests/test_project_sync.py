import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_project_sync
from core.logic.job_ledger import upsert_job


class ProjectSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "project.json").write_text(json.dumps({"name": "Film", "revision": 1}), encoding="utf-8")
        self.ledger = self.root / "ledger"
        self.sessions = self.root / "sessions"
        self.patches = [
            patch.object(routes_project_sync, "VAULT_DIR", self.vault),
            patch.object(routes_project_sync, "LEDGER_DIR", self.ledger),
            patch.object(routes_project_sync, "STATE_DIR", self.sessions),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])
        self.addCleanup(self.temp_dir.cleanup)
        app = FastAPI()
        app.include_router(routes_project_sync.router, prefix="/api/project-sync")
        self.client = TestClient(app)

    def test_sessions_share_project_and_task_revision(self):
        upsert_job(
            "video", "video-1", project_id="film", status="processing",
            request_snapshot={"model_id": "model-video", "scene_id": "scene-1", "shot_id": "shot-1"},
            state={"progress": 0.4}, root=self.ledger,
        )
        registered = self.client.post("/api/project-sync/film/sessions", json={
            "client_id": "browser-client-1", "device_name": "前辈手机", "platform": "mobile-browser",
        })
        self.assertEqual(registered.status_code, 201, registered.text)
        session = registered.json()["session"]
        state = registered.json()["state"]
        self.assertEqual(state["project_id"], "film")
        self.assertEqual(len(state["active_tasks"]), 1)
        self.assertEqual(state["active_tasks"][0]["shot_id"], "shot-1")
        self.assertEqual(len(state["sessions"]), 1)

        before = state["state_hash"]
        (self.project / "project.json").write_text(json.dumps({"name": "Film", "revision": 2}), encoding="utf-8")
        next_state = self.client.get("/api/project-sync/film/state")
        self.assertEqual(next_state.status_code, 200, next_state.text)
        self.assertNotEqual(next_state.json()["state_hash"], before)

        heartbeat = self.client.post(f"/api/project-sync/film/sessions/{session['session_id']}/heartbeat")
        self.assertEqual(heartbeat.status_code, 200, heartbeat.text)
        deleted = self.client.delete(f"/api/project-sync/film/sessions/{session['session_id']}")
        self.assertEqual(deleted.status_code, 200, deleted.text)

    def test_invalid_or_missing_project_is_rejected(self):
        invalid = self.client.post("/api/project-sync/film/sessions", json={"client_id": "bad"})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        missing = self.client.get("/api/project-sync/missing/state")
        self.assertEqual(missing.status_code, 404, missing.text)


if __name__ == "__main__":
    unittest.main()
