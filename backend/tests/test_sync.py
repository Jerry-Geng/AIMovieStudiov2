import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_sync
from core import project_history


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "project.json").write_text(json.dumps({"name": "Film"}), encoding="utf-8")
        self.source = self.root / "local-materials"
        self.target = self.root / "nas-materials"
        self.source.mkdir()
        self.target.mkdir()
        self.patch = patch.object(routes_sync, "VAULT_DIR", self.vault)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

        app = FastAPI()
        app.include_router(routes_sync.router, prefix="/api/sync")
        self.client = TestClient(app)

    def create_mapping(self, **overrides):
        payload = {
            "name": "工作素材",
            "source_root": str(self.source),
            "target_root": str(self.target),
            "direction": "bidirectional",
            "include_globs": ["**"],
            "exclude_globs": [],
        }
        payload.update(overrides)
        response = self.client.post("/api/sync/film/mappings", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    @staticmethod
    def resolution(relative_path, resolution):
        return {"relative_path": relative_path, "resolution": resolution}

    def test_scan_apply_is_hash_checked_and_never_deletes(self):
        (self.source / "scene.txt").write_text("source scene", encoding="utf-8")
        (self.target / "old.txt").write_text("keep this file", encoding="utf-8")
        (self.source / "conflict.txt").write_text("local", encoding="utf-8")
        (self.target / "conflict.txt").write_text("nas", encoding="utf-8")
        (self.source / "same.txt").write_text("same", encoding="utf-8")
        (self.target / "same.txt").write_text("same", encoding="utf-8")

        mapping = self.create_mapping()
        scan_response = self.client.post(f"/api/sync/film/mappings/{mapping['id']}/scan")
        self.assertEqual(scan_response.status_code, 200, scan_response.text)
        scan = scan_response.json()
        self.assertEqual(scan["counts"]["source_only"], 1)
        self.assertEqual(scan["counts"]["target_only"], 1)
        self.assertEqual(scan["counts"]["conflict"], 1)
        self.assertEqual(scan["delete_policy"], "never")

        applied = self.client.post(
            f"/api/sync/film/mappings/{mapping['id']}/apply",
            json={
                "scan_id": scan["scan_id"],
                "resolutions": [
                    self.resolution("scene.txt", "source_to_target"),
                    self.resolution("old.txt", "target_to_source"),
                    self.resolution("conflict.txt", "skip"),
                ],
            },
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["files_deleted"], 0)
        self.assertEqual((self.target / "scene.txt").read_text(encoding="utf-8"), "source scene")
        self.assertEqual((self.source / "old.txt").read_text(encoding="utf-8"), "keep this file")
        self.assertEqual((self.target / "old.txt").read_text(encoding="utf-8"), "keep this file")
        self.assertEqual((self.source / "conflict.txt").read_text(encoding="utf-8"), "local")
        self.assertEqual((self.target / "conflict.txt").read_text(encoding="utf-8"), "nas")

        snapshot = project_history.create_snapshot(self.project)
        self.assertFalse(any(item["path"].startswith(".sync/") for item in snapshot["files"]))

    def test_apply_rejects_file_changed_after_scan(self):
        (self.source / "stale.txt").write_text("before", encoding="utf-8")
        mapping = self.create_mapping()
        scan = self.client.post(f"/api/sync/film/mappings/{mapping['id']}/scan").json()
        (self.source / "stale.txt").write_text("after", encoding="utf-8")
        response = self.client.post(
            f"/api/sync/film/mappings/{mapping['id']}/apply",
            json={"scan_id": scan["scan_id"], "resolutions": [self.resolution("stale.txt", "source_to_target")]},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertFalse((self.target / "stale.txt").exists())

    def test_mapping_lifecycle_and_nested_roots_are_validated(self):
        response = self.client.post("/api/sync/film/mappings", json={
            "name": "非法嵌套",
            "source_root": str(self.source),
            "target_root": str(self.source / "child"),
        })
        self.assertEqual(response.status_code, 422, response.text)

        mapping = self.create_mapping(direction="source_to_target")
        listed = self.client.get("/api/sync/film/mappings")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["mappings"]), 1)
        updated = self.client.put(f"/api/sync/film/mappings/{mapping['id']}", json={"enabled": False, "name": "已停用"})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertFalse(updated.json()["enabled"])
        scan = self.client.post(f"/api/sync/film/mappings/{mapping['id']}/scan")
        self.assertEqual(scan.status_code, 409, scan.text)
        deleted = self.client.delete(f"/api/sync/film/mappings/{mapping['id']}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["files_deleted"], 0)


if __name__ == "__main__":
    unittest.main()
