import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_project_backups
from core.logic.job_ledger import list_jobs, upsert_job


class ProjectBackupsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "project.json").write_text(json.dumps({"name": "Film", "revision": 1}), encoding="utf-8")
        (self.project / "shots.json").write_text(json.dumps([{"id": "shot-1", "prompt": "wide"}]), encoding="utf-8")
        (self.project / "frame.png").write_bytes(b"synthetic-frame-bytes")
        (self.project / ".sync" / "mapping").mkdir(parents=True)
        (self.project / ".sync" / "mapping" / "state.json").write_text("must not be archived", encoding="utf-8")
        (self.project / ".history" / "snapshots").mkdir(parents=True)
        self.backups = self.root / "backups"
        self.ledger = self.root / "ledger"
        self.patches = [
            patch.object(routes_project_backups, "VAULT_DIR", self.vault),
            patch.object(routes_project_backups, "BACKUP_DIR", self.backups),
            patch.object(routes_project_backups, "LEDGER_DIR", self.ledger),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])
        self.addCleanup(self.temp_dir.cleanup)

        app = FastAPI()
        app.include_router(routes_project_backups.router, prefix="/api/project-backups")
        self.client = TestClient(app)

    def test_full_backup_lists_downloads_and_restores_verified_media_and_jobs(self):
        upsert_job(
            "video", "video-1", project_id="film", status="completed",
            request_snapshot={"model_id": "model-video"},
            result_snapshot={"output_count": 1}, root=self.ledger,
        )
        created = self.client.post("/api/project-backups/film", json={"label": "交付前备份"})
        self.assertEqual(created.status_code, 201, created.text)
        summary = created.json()
        self.assertEqual(summary["media_policy"], "included_as_bytes")
        self.assertEqual(summary["task_ledger_count"], 1)

        listed = self.client.get("/api/project-backups/film")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["backups"][0]["backup_id"], summary["backup_id"])
        manifest = self.client.get(f"/api/project-backups/film/{summary['backup_id']}")
        self.assertEqual(manifest.status_code, 200, manifest.text)
        self.assertTrue(any(item["path"] == "frame.png" for item in manifest.json()["manifest"]["files"]))
        downloaded = self.client.get(f"/api/project-backups/film/{summary['backup_id']}/download")
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertGreater(len(downloaded.content), 0)

        restored = self.client.post(
            f"/api/project-backups/film/{summary['backup_id']}/restore",
            json={"target_project_id": "film-restored"},
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        restored_dir = self.vault / "film-restored"
        self.assertEqual(json.loads((restored_dir / "project.json").read_text())["name"], "Film")
        self.assertEqual((restored_dir / "frame.png").read_bytes(), b"synthetic-frame-bytes")
        self.assertFalse((restored_dir / ".sync").exists())
        restored_jobs = list_jobs(project_id="film-restored", root=self.ledger)
        self.assertEqual(len(restored_jobs), 1)
        self.assertTrue(restored_jobs[0]["job_id"].startswith("restore_"))
        self.assertTrue((restored_dir / "audit.json").is_file())

    def test_metadata_only_backup_excludes_media_and_requires_explicit_overwrite(self):
        created = self.client.post("/api/project-backups/film", json={
            "label": "元数据备份", "include_media": False, "include_task_ledger": False,
        })
        self.assertEqual(created.status_code, 201, created.text)
        backup_id = created.json()["backup_id"]
        manifest = self.client.get(f"/api/project-backups/film/{backup_id}").json()["manifest"]
        self.assertEqual(manifest["media_policy"], "metadata_only")
        self.assertEqual(manifest["task_ledger"], [])
        self.assertFalse(any(item["path"] == "frame.png" for item in manifest["files"]))

        target = self.vault / "film-copy"
        target.mkdir()
        (target / "keep.txt").write_text("keep", encoding="utf-8")
        blocked = self.client.post(f"/api/project-backups/film/{backup_id}/restore", json={"target_project_id": "film-copy"})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        restored = self.client.post(f"/api/project-backups/film/{backup_id}/restore", json={
            "target_project_id": "film-copy", "overwrite": True,
        })
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertTrue((target / "keep.txt").is_file())
        self.assertFalse((target / "frame.png").exists())

    def test_restore_rejects_archive_path_traversal_and_hash_mismatch(self):
        folder = self.backups / "film"
        folder.mkdir(parents=True)
        manifest = {
            "format": "ai-movie-studio-project-backup",
            "schema_version": 1,
            "backup_id": "backup_malicious",
            "source_project_id": "film",
            "label": "malicious",
            "created_at": "2026-01-01T00:00:00Z",
            "files": [{"path": "escape.txt", "archive_path": "project/../escape.txt", "sha256": "0" * 64, "bytes": 1, "kind": "metadata"}],
            "task_ledger": [],
        }
        with tarfile.open(folder / "backup_malicious.tar.gz", "w:gz") as archive:
            manifest_bytes = json.dumps(manifest).encode("utf-8")
            manifest_info = tarfile.TarInfo("manifest.json")
            manifest_info.size = len(manifest_bytes)
            archive.addfile(manifest_info, io.BytesIO(manifest_bytes))
            file_info = tarfile.TarInfo("project/../escape.txt")
            file_info.size = 1
            archive.addfile(file_info, io.BytesIO(b"x"))
        response = self.client.post(
            "/api/project-backups/film/backup_malicious/restore",
            json={"target_project_id": "unsafe-target"},
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse((self.vault / "escape.txt").exists())

    def test_invalid_project_and_backup_ids_are_rejected(self):
        self.assertEqual(self.client.get("/api/project-backups/missing").status_code, 404)
        self.assertEqual(self.client.get("/api/project-backups/film/not-a-backup").status_code, 404)
        self.assertEqual(self.client.get("/api/project-backups/film/../escape").status_code, 404)


if __name__ == "__main__":
    unittest.main()
