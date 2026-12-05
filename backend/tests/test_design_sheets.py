import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_design_sheets


class DesignSheetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "assets.json").write_text(json.dumps([
            {"id": "asset-hero", "name": "Hero", "type": "character"},
        ]), encoding="utf-8")
        app = FastAPI()
        app.include_router(routes_design_sheets.router, prefix="/sheets")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_design_sheets, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_purpose_versions_and_review_status_are_persistent(self):
        first = self.client.post("/sheets/demo", json={
            "asset_id": "asset-hero",
            "purpose": "turnaround",
            "path": "/assets/demo/hero-turnaround.png",
            "source": {"model_id": "qwen_image_edit", "seed": 42},
        })
        self.assertEqual(first.status_code, 200, first.text)
        record = first.json()
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["revision"], 1)

        second = self.client.post("/sheets/demo", json={
            "asset_id": "asset-hero",
            "purpose": "turnaround",
            "path": "/assets/demo/hero-turnaround-v2.png",
            "source": {"model_id": "qwen_image_edit", "seed": 43},
        })
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["version"], 2)

        listed = self.client.get("/sheets/demo/asset-hero")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item["version"] for item in listed.json()["sheets"]], [1, 2])

        approved = self.client.put(f"/sheets/demo/asset-hero/{record['id']}", json={
            "expected_revision": 1,
            "status": "approved",
            "notes": "Identity approved",
        })
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "approved")
        self.assertEqual(approved.json()["revision"], 2)

        stale = self.client.put(f"/sheets/demo/asset-hero/{record['id']}", json={
            "expected_revision": 1,
            "status": "rejected",
        })
        self.assertEqual(stale.status_code, 409, stale.text)

    def test_unknown_asset_is_rejected(self):
        response = self.client.post("/sheets/demo", json={
            "asset_id": "asset-missing",
            "purpose": "front",
            "path": "/assets/demo/missing.png",
        })
        self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()
