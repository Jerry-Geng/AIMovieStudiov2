import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_director


class DirectorSessionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        self.vault_patch = patch.object(routes_director, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.env_patch = patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        routes_director._SESSION_LOCKS.clear()
        self.addCleanup(routes_director._SESSION_LOCKS.clear)

        app = FastAPI()
        app.include_router(routes_director.router, prefix="/director")
        self.client = TestClient(app)

    def test_session_persists_context_and_messages_as_structured_cards(self):
        created = self.client.post("/director/demo/sessions", json={
            "title": "第一幕导演台",
            "context": {"scope": "scene", "focus": "雨夜车站", "scene_ids": ["scene-1"]},
        })
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["id"]

        updated = self.client.patch(f"/director/demo/sessions/{session_id}", json={
            "context": {"scope": "shot", "focus": "角色从车站入口走向月台", "shot_ids": ["shot-1"]},
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["context"]["scope"], "shot")

        response = self.client.post(f"/director/demo/sessions/{session_id}/messages", json={
            "content": "把这一段拆成三个有节奏的镜头",
        })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["messages"]), 2)
        self.assertEqual(payload["messages"][0]["role"], "user")
        self.assertEqual(payload["messages"][1]["role"], "assistant")
        self.assertEqual(len(payload["cards"]), 1)
        self.assertEqual(payload["cards"][0]["status"], "proposed")
        self.assertFalse(payload["cards"][0]["payload"]["safe_to_apply"])
        self.assertFalse((self.project_dir / "scenes.json").exists())
        self.assertFalse((self.project_dir / "shots.json").exists())

        persisted = self.client.get(f"/director/demo/sessions/{session_id}")
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual(persisted.json()["context"]["shot_ids"], ["shot-1"])
        self.assertEqual(len(persisted.json()["messages"]), 2)

    def test_card_decision_only_changes_session_and_is_not_project_apply(self):
        created = self.client.post("/director/demo/sessions", json={}).json()
        session_id = created["id"]
        generated = self.client.post(f"/director/demo/sessions/{session_id}/messages", json={"content": "设计一个角色卡"})
        card_id = generated.json()["cards"][0]["id"]

        accepted = self.client.post(
            f"/director/demo/sessions/{session_id}/cards/{card_id}/decision",
            json={"status": "accepted"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["cards"][0]["status"], "accepted")
        self.assertFalse((self.project_dir / "assets.json").exists())

        repeated = self.client.post(
            f"/director/demo/sessions/{session_id}/cards/{card_id}/decision",
            json={"status": "rejected"},
        )
        self.assertEqual(repeated.status_code, 409)

    def test_unknown_project_and_session_are_rejected(self):
        self.assertEqual(self.client.get("/director/missing/sessions").status_code, 404)
        self.assertEqual(self.client.get("/director/demo/sessions/missing").status_code, 404)


if __name__ == "__main__":
    unittest.main()
