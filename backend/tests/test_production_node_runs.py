import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_canvas
from core.logic import job_ledger


class ProductionNodeRunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.ledger = self.vault / "ledger"
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()

        app = FastAPI()
        app.include_router(routes_canvas.router, prefix="/canvas")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.addCleanup(routes_canvas._NODE_RUN_TASKS.clear)
        self.addCleanup(routes_canvas._NODE_RUN_LOCKS.clear)

        self.vault_patch = patch.object(routes_canvas, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.upsert_patch = patch.object(routes_canvas, "upsert_job", side_effect=self._upsert_job)
        self.list_patch = patch.object(routes_canvas, "list_jobs", side_effect=self._list_jobs)
        self.upsert_patch.start()
        self.list_patch.start()
        self.addCleanup(self.upsert_patch.stop)
        self.addCleanup(self.list_patch.stop)

    def _upsert_job(self, *args, **kwargs):
        kwargs["root"] = self.ledger
        return job_ledger.upsert_job(*args, **kwargs)

    def _list_jobs(self, *args, **kwargs):
        kwargs["root"] = self.ledger
        return job_ledger.list_jobs(*args, **kwargs)

    def _put_graph(self, nodes, connections=None, runs=None, media_references=None):
        response = self.client.put("/canvas/demo", json={
            "graph": {
                "schema_version": 1,
                "nodes": nodes,
                "connections": connections or [],
                "runs": runs or [],
                "media_references": media_references or [],
            },
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_run_can_pause_resume_stop_and_matches_ledger(self):
        self._put_graph([{
            "id": "text-node", "kind": "text", "title": "文本",
            "config": {"control_duration_ms": 5000},
            "outputs": [{"id": "text", "name": "文本", "type": "text"}],
        }])
        started = self.client.post("/canvas/demo/nodes/text-node/run", json={"scope": "single"})
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["runs"][0]["id"]

        paused = self.client.post(f"/canvas/demo/runs/{run_id}/pause")
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()["runs"][0]["status"], "paused")
        listed = self.client.get("/canvas/demo/runs")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["runs"][0]["status"], "paused")
        self.assertEqual(listed.json()["jobs"][0]["status"], "paused")

        resumed = self.client.post(f"/canvas/demo/runs/{run_id}/resume")
        self.assertEqual(resumed.status_code, 200, resumed.text)
        stopped = self.client.post(f"/canvas/demo/runs/{run_id}/stop")
        self.assertEqual(stopped.status_code, 200, stopped.text)
        self.assertEqual(stopped.json()["runs"][0]["status"], "cancelled")
        self.assertEqual(self.client.get("/canvas/demo/runs").json()["jobs"][0]["status"], "cancelled")

    def test_downstream_scope_creates_one_run_per_reachable_node(self):
        self._put_graph(
            [
                {"id": "text", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]},
                {"id": "image", "kind": "image", "config": {"control_duration_ms": 5000}, "inputs": [{"id": "prompt", "name": "提示词", "type": "text"}], "outputs": [{"id": "image", "name": "图片", "type": "image"}]},
                {"id": "video", "kind": "video", "config": {"control_duration_ms": 5000}, "inputs": [{"id": "image", "name": "首帧", "type": "image"}]},
            ],
            [
                {"id": "text-image", "source_node_id": "text", "source_port_id": "text", "target_node_id": "image", "target_port_id": "prompt"},
                {"id": "image-video", "source_node_id": "image", "source_port_id": "image", "target_node_id": "video", "target_port_id": "image"},
            ],
        )
        response = self.client.post("/canvas/demo/nodes/text/run", json={"scope": "downstream"})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual({run["node_id"] for run in response.json()["runs"]}, {"text", "image", "video"})
        for run in response.json()["runs"]:
            self.client.post(f"/canvas/demo/runs/{run['id']}/stop")

    def test_failed_run_can_retry_and_clears_old_ledger_error(self):
        self._put_graph(
            [{"id": "text", "kind": "text", "outputs": [{"id": "text", "name": "文本", "type": "text"}]}],
            runs=[{
                "id": "run-failed", "node_id": "text", "status": "failed", "error": "boom",
                "input_snapshot": {"prompt": "synthetic"}, "input_references": ["media-input"],
                "output_references": ["node-run://demo/text/old"], "attempt": 1, "progress": 100,
            }],
            media_references=[
                {"id": "media-input", "kind": "asset", "source_id": "cast", "version_id": "cast-v1", "url": "/assets/demo/cast/v1.png", "snapshot": {"name": "Ada"}},
                {"id": "node-run://demo/text/old", "kind": "node_output", "source_id": "text", "version_id": "run-failed:attempt-1", "url": "node-run://demo/text/old", "snapshot": {"prompt": "old"}},
            ],
        )
        response = self.client.post("/canvas/demo/runs/run-failed/retry")
        self.assertEqual(response.status_code, 200, response.text)
        retried = response.json()["runs"][0]
        self.assertEqual(retried["status"], "queued")
        self.assertEqual(retried["attempt"], 2)
        self.assertIsNone(retried["error"])
        self.assertNotEqual(retried["id"], "run-failed")
        self.assertIsNone(response.json()["jobs"][0]["error"])
        persisted = self.client.get("/canvas/demo").json()["graph"]["runs"]
        old = next(run for run in persisted if run["id"] == "run-failed")
        self.assertEqual(old["output_references"], ["node-run://demo/text/old"])
        self.assertEqual(old["input_references"], ["media-input"])
        self.client.post(f"/canvas/demo/runs/{retried['id']}/stop")

    def test_completed_run_records_duration_for_history(self):
        self._put_graph([{
            "id": "text", "kind": "text", "config": {"control_duration_ms": 50},
            "outputs": [{"id": "text", "name": "文本", "type": "text"}],
        }])
        reference = self.client.post("/canvas/demo/media-references", json={
            "kind": "take", "source_id": "shot-1", "version_id": "take-v1",
            "url": "/assets/demo/shots/shot-1/take-v1.mp4", "snapshot": {"seed": 42},
        }).json()
        started = self.client.post("/canvas/demo/nodes/text/run", json={
            "scope": "single", "input_references": [reference["id"]],
        })
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["runs"][0]["id"]

        deadline = time.monotonic() + 2
        completed = None
        while time.monotonic() < deadline:
            listed = self.client.get("/canvas/demo/runs")
            completed = next(run for run in listed.json()["runs"] if run["id"] == run_id)
            if completed["status"] == "succeeded":
                break
            time.sleep(0.02)
        self.assertIsNotNone(completed)
        self.assertEqual(completed["status"], "succeeded")
        self.assertIsInstance(completed["duration_ms"], int)
        self.assertGreaterEqual(completed["duration_ms"], 0)
        self.assertEqual(completed["input_references"], [reference["id"]])
        output_id = completed["output_references"][0]
        graph_state = self.client.get("/canvas/demo").json()["graph"]
        output_reference = next(item for item in graph_state["media_references"] if item["id"] == output_id)
        self.assertEqual(output_reference["kind"], "node_output")
        self.assertEqual(output_reference["source_id"], "text")
        self.assertEqual(output_reference["snapshot"]["input_references"], [reference["id"]])


if __name__ == "__main__":
    unittest.main()
