import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_canvas, routes_director, routes_director_skill
from core.logic import job_ledger


class DirectorSkillTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.ledger = self.vault / "ledger"
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()

        app = FastAPI()
        app.include_router(routes_canvas.router, prefix="/canvas")
        app.include_router(routes_director_skill.router, prefix="/skill")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.addCleanup(routes_canvas._NODE_RUN_TASKS.clear)
        self.addCleanup(routes_canvas._NODE_RUN_LOCKS.clear)
        self.addCleanup(routes_director_skill._SKILL_LOCKS.clear)

        self.director_vault_patch = patch.object(routes_director, "VAULT_DIR", self.vault)
        self.canvas_vault_patch = patch.object(routes_canvas, "VAULT_DIR", self.vault)
        self.director_vault_patch.start()
        self.canvas_vault_patch.start()
        self.addCleanup(self.director_vault_patch.stop)
        self.addCleanup(self.canvas_vault_patch.stop)

        self.env_patch = patch.dict(
            os.environ,
            {"DIRECTOR_SKILL_TOKEN": "skill-secret", "OPENAI_API_KEY": ""},
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.upsert_patch = patch.object(routes_canvas, "upsert_job", side_effect=self._upsert_job)
        self.canvas_list_patch = patch.object(routes_canvas, "list_jobs", side_effect=self._list_jobs)
        self.skill_list_patch = patch.object(routes_director_skill, "list_jobs", side_effect=self._list_jobs)
        self.upsert_patch.start()
        self.canvas_list_patch.start()
        self.skill_list_patch.start()
        self.addCleanup(self.upsert_patch.stop)
        self.addCleanup(self.canvas_list_patch.stop)
        self.addCleanup(self.skill_list_patch.stop)

    def _upsert_job(self, *args, **kwargs):
        kwargs["root"] = self.ledger
        return job_ledger.upsert_job(*args, **kwargs)

    def _list_jobs(self, *args, **kwargs):
        kwargs["root"] = self.ledger
        return job_ledger.list_jobs(*args, **kwargs)

    def _headers(self, key: str | None = None):
        headers = {"Authorization": "Bearer skill-secret"}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers

    def _put_graph(self):
        response = self.client.put("/canvas/demo", json={
            "graph": {
                "schema_version": 1,
                "nodes": [{
                    "id": "text-node",
                    "kind": "text",
                    "title": "文本",
                    "config": {"control_duration_ms": 5000},
                    "outputs": [{"id": "text", "name": "文本", "type": "text"}],
                }],
                "connections": [],
                "runs": [],
                "media_references": [],
            },
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_skill_requires_token_and_returns_project_summary(self):
        self.assertEqual(self.client.get("/skill/demo/summary").status_code, 401)
        self.assertEqual(
            self.client.get("/skill/demo/summary", headers={"Authorization": "Bearer wrong"}).status_code,
            401,
        )
        with patch.dict(os.environ, {"DIRECTOR_SKILL_TOKEN": ""}, clear=False):
            self.assertEqual(self.client.get("/skill/demo/summary", headers=self._headers()).status_code, 503)

        (self.project_dir / "scenes.json").write_text(json.dumps([{"id": "scene-1"}]), encoding="utf-8")
        (self.project_dir / "shots.json").write_text(json.dumps([{"id": "shot-1"}]), encoding="utf-8")
        (self.project_dir / "assets.json").write_text(json.dumps([{"id": "asset-1"}]), encoding="utf-8")
        summary = self.client.get("/skill/demo/summary", headers=self._headers())
        self.assertEqual(summary.status_code, 200, summary.text)
        payload = summary.json()
        self.assertEqual(payload["scene_count"], 1)
        self.assertEqual(payload["shot_count"], 1)
        self.assertEqual(payload["asset_count"], 1)
        self.assertFalse(payload["timeline_present"])
        self.assertEqual(payload["job_count"], 0)
        self.assertEqual(self.client.get("/skill/demo/jobs?limit=0", headers=self._headers()).status_code, 422)

    def test_mutating_skill_calls_are_idempotent_and_reject_key_reuse(self):
        missing_key = self.client.post("/skill/demo/sessions", headers=self._headers(), json={})
        self.assertEqual(missing_key.status_code, 400, missing_key.text)

        first = self.client.post(
            "/skill/demo/sessions",
            headers=self._headers("session-1"),
            json={"title": "外部导演会话"},
        )
        self.assertEqual(first.status_code, 201, first.text)
        session = first.json()
        repeated = self.client.post(
            "/skill/demo/sessions",
            headers=self._headers("session-1"),
            json={"title": "外部导演会话"},
        )
        self.assertEqual(repeated.status_code, 201, repeated.text)
        self.assertEqual(repeated.json(), session)

        reused = self.client.post(
            "/skill/demo/sessions",
            headers=self._headers("session-1"),
            json={"title": "另一个会话"},
        )
        self.assertEqual(reused.status_code, 409, reused.text)

        creative = self.client.post(
            f"/skill/demo/sessions/{session['id']}/creative-plans",
            headers=self._headers("creative-1"),
            json={"idea": "停电城市中的未来求救信号"},
        )
        self.assertEqual(creative.status_code, 201, creative.text)
        creative_repeat = self.client.post(
            f"/skill/demo/sessions/{session['id']}/creative-plans",
            headers=self._headers("creative-1"),
            json={"idea": "停电城市中的未来求救信号"},
        )
        self.assertEqual(creative_repeat.status_code, 201, creative_repeat.text)
        self.assertEqual(creative_repeat.json(), creative.json())
        self.assertEqual(len(creative.json()["creative_plans"]), 1)

    def test_skill_can_submit_node_once_and_query_sanitized_jobs(self):
        self._put_graph()
        started = self.client.post(
            "/skill/demo/nodes/text-node/run",
            headers=self._headers("run-1"),
            json={"scope": "single", "input_snapshot": {"prompt": "synthetic"}},
        )
        self.assertEqual(started.status_code, 202, started.text)
        repeated = self.client.post(
            "/skill/demo/nodes/text-node/run",
            headers=self._headers("run-1"),
            json={"scope": "single", "input_snapshot": {"prompt": "synthetic"}},
        )
        self.assertEqual(repeated.status_code, 202, repeated.text)
        self.assertEqual(repeated.json(), started.json())
        run_id = started.json()["runs"][0]["id"]

        stopped = self.client.post(f"/canvas/demo/runs/{run_id}/stop")
        self.assertEqual(stopped.status_code, 200, stopped.text)
        deadline = time.monotonic() + 1
        jobs = None
        while time.monotonic() < deadline:
            jobs = self.client.get("/skill/demo/jobs?status=cancelled", headers=self._headers())
            if jobs.json()["total"]:
                break
            time.sleep(0.02)
        self.assertIsNotNone(jobs)
        self.assertEqual(jobs.status_code, 200, jobs.text)
        self.assertEqual(jobs.json()["total"], 1)
        self.assertNotIn("request_snapshot", jobs.json()["jobs"][0])
        summary = self.client.get("/skill/demo/summary", headers=self._headers())
        self.assertEqual(summary.json()["active_job_count"], 0)


if __name__ == "__main__":
    unittest.main()
