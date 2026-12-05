import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_project_history
from core import audit_middleware
from core.logic.job_ledger import upsert_job


class ProjectHistoryTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "project.json").write_text(json.dumps({"name": "Film", "revision": 1}), encoding="utf-8")
        (self.project / "shots.json").write_text(json.dumps([{"id": "shot-1", "prompt": "old"}]), encoding="utf-8")
        (self.project / "secret.mp4").write_bytes(b"private media placeholder")
        self.ledger = self.root / "ledger"
        self.history_patch = patch.object(routes_project_history, "VAULT_DIR", self.vault)
        self.history_patch.start()
        self.ledger_patch = patch.object(routes_project_history, "LEDGER_DIR", self.ledger)
        self.ledger_patch.start()
        self.audit_patch = patch.object(audit_middleware, "VAULT_DIR", self.vault)
        self.audit_patch.start()
        self.addCleanup(self.audit_patch.stop)
        self.addCleanup(self.ledger_patch.stop)
        self.addCleanup(self.history_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

        app = FastAPI()
        app.add_middleware(audit_middleware.AuditMiddleware)
        app.include_router(routes_project_history.router, prefix="/api/project-history")

        @app.put("/api/timeline/film")
        async def mutate_timeline():
            return {"ok": True}

        self.client = TestClient(app)

    def test_snapshot_compare_restore_and_metadata_only_policy(self):
        created = self.client.post("/api/project-history/film/snapshots", json={
            "label": "基线", "note": "开始剪辑前",
        })
        self.assertEqual(created.status_code, 201, created.text)
        snapshot = created.json()
        self.assertEqual(snapshot["media_policy"], "metadata_only")
        self.assertFalse(any(item["path"].endswith(".mp4") for item in snapshot["files"]))

        (self.project / "shots.json").write_text(json.dumps([{"id": "shot-1", "prompt": "new"}]), encoding="utf-8")
        (self.project / "new-config.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
        comparison = self.client.get(f"/api/project-history/film/snapshots/{snapshot['id']}/compare")
        self.assertEqual(comparison.status_code, 200, comparison.text)
        self.assertFalse(comparison.json()["matches"])
        self.assertIn("shots.json", comparison.json()["changed"])
        self.assertIn("new-config.json", comparison.json()["added"])

        restored = self.client.post(f"/api/project-history/film/snapshots/{snapshot['id']}/restore", json={
            "expected_state_hash": comparison.json()["current_state_hash"],
        })
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(json.loads((self.project / "shots.json").read_text())[0]["prompt"], "old")
        self.assertTrue((self.project / "new-config.json").exists(), "restore must preserve extra current metadata")
        self.assertEqual(restored.json()["media_policy"], "metadata_only")
        self.assertTrue(restored.json()["safety_snapshot"]["id"].startswith("snapshot_"))

        snapshots = self.client.get("/api/project-history/film/snapshots")
        self.assertEqual(snapshots.status_code, 200, snapshots.text)
        self.assertGreaterEqual(len(snapshots.json()["snapshots"]), 2)
        audit = self.client.get("/api/project-history/film/audit")
        self.assertEqual(audit.status_code, 200, audit.text)
        self.assertIn("snapshot.restore", {item["action"] for item in audit.json()["events"]})

    def test_restore_expected_hash_blocks_stale_write(self):
        snapshot = self.client.post("/api/project-history/film/snapshots", json={}).json()
        (self.project / "project.json").write_text(json.dumps({"name": "changed"}), encoding="utf-8")
        response = self.client.post(f"/api/project-history/film/snapshots/{snapshot['id']}/restore", json={
            "expected_state_hash": snapshot["state_hash"],
        })
        self.assertEqual(response.status_code, 409, response.text)

    def test_audit_middleware_and_cost_rollup(self):
        changed = self.client.put("/api/timeline/film")
        self.assertEqual(changed.status_code, 200, changed.text)
        events = self.client.get("/api/project-history/film/audit").json()["events"]
        self.assertTrue(any(item["action"] == "api.timeline.put" and item["status_code"] == 200 for item in events))

        upsert_job(
            "image", "job-1", project_id="film", status="completed",
            request_snapshot={"resource_estimate": {"wall_clock_seconds": 10, "compute_seconds": 4, "cost": {"amount": 0.2}}},
            result_snapshot={"resource_actual": {"duration_seconds": 7, "compute_seconds": 5}}, root=self.ledger,
        )
        upsert_job(
            "video", "job-2", project_id="film", status="failed",
            request_snapshot={"resource_estimate": {"wall_clock_seconds": 20, "compute_seconds": 8}}, root=self.ledger,
        )
        costs = self.client.get("/api/project-history/film/costs")
        self.assertEqual(costs.status_code, 200, costs.text)
        self.assertEqual(costs.json()["totals"]["jobs"], 2)
        self.assertEqual(costs.json()["totals"]["completed"], 1)
        self.assertEqual(costs.json()["totals"]["failed"], 1)
        self.assertEqual(costs.json()["totals"]["compute_seconds"], 13)


if __name__ == "__main__":
    unittest.main()
