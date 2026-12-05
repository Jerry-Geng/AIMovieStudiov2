import tempfile
import unittest
from pathlib import Path

from core.logic.job_ledger import list_jobs, read_job, upsert_job


class JobLedgerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "ledger"

    def test_upsert_preserves_immutable_request_and_updates_state(self):
        first = upsert_job(
            "scene_queue",
            "batch-1",
            project_id="demo",
            status="running",
            request_snapshot={"model_id": "qwen", "shot_ids": ["one"]},
            state={"active_shot": "one"},
            root=self.root,
        )
        second = upsert_job(
            "scene_queue",
            "batch-1",
            project_id="demo",
            status="completed",
            state={"active_shot": None},
            result_snapshot={"completed": ["one"]},
            root=self.root,
        )
        self.assertEqual(first["created_at"], second["created_at"])
        self.assertEqual(second["request_snapshot"], {"model_id": "qwen", "shot_ids": ["one"]})
        self.assertEqual(second["state"], {"active_shot": None})
        self.assertEqual(second["result_snapshot"], {"completed": ["one"]})
        self.assertEqual(read_job("scene_queue", "batch-1", self.root), second)

    def test_list_jobs_filters_projects_and_ignores_invalid_records(self):
        upsert_job("audio", "audio-1", project_id="demo", status="processing", root=self.root)
        upsert_job("video", "video-1", project_id="other", status="completed", root=self.root)
        (self.root / "audio" / "broken.json").parent.mkdir(parents=True, exist_ok=True)
        (self.root / "audio" / "broken.json").write_text("not json", encoding="utf-8")
        jobs = list_jobs(project_id="demo", root=self.root)
        self.assertEqual([(item["job_type"], item["job_id"]) for item in jobs], [("audio", "audio-1")])

    def test_invalid_identity_is_rejected_before_writing(self):
        with self.assertRaises(ValueError):
            upsert_job("audio/jobs", "audio-1", project_id="demo", status="pending", root=self.root)
        with self.assertRaises(ValueError):
            upsert_job("audio", "../audio-1", project_id="demo", status="pending", root=self.root)
        self.assertFalse(self.root.exists())

    def test_clear_error_removes_previous_failure_on_retry(self):
        upsert_job("production_node", "run-1", project_id="demo", status="failed", error="boom", root=self.root)
        retried = upsert_job(
            "production_node", "run-1", project_id="demo", status="queued", clear_error=True, root=self.root,
        )
        self.assertIsNone(retried["error"])
