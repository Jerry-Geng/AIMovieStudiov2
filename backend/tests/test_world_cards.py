import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_world_cards


class WorldCardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        for project_id in ("demo", "other"):
            project = self.vault / project_id
            project.mkdir()
            (project / "assets.json").write_text(json.dumps([
                {"id": "asset-hero", "name": "Hero", "type": "character"},
            ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_world_cards.router, prefix="/cards")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_world_cards, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_project_card_versions_and_expected_revision(self):
        created = self.client.post("/cards/", json={
            "project_id": "demo",
            "kind": "character",
            "name": "Ada",
            "linked_asset_id": "asset-hero",
            "summary": "A precise, reserved investigator.",
            "traits": ["short black hair", "amber coat"],
            "wardrobe_states": [{"name": "field", "description": "Coat and boots"}],
            "relationships": [{"target_name": "Mira", "relation": "sister"}],
            "timeline_states": [{"name": "before case", "description": "Still at the bureau"}],
            "style_bible": {"palette": "warm amber"},
        })
        self.assertEqual(created.status_code, 200, created.text)
        card = created.json()
        self.assertEqual(card["revision"], 1)
        self.assertEqual(card["history_count"], 1)

        listed = self.client.get("/cards/demo")
        self.assertEqual([item["name"] for item in listed.json()["cards"]], ["Ada"])
        self.assertEqual(self.client.get("/cards/other").json()["cards"], [])

        updated = self.client.put(f"/cards/demo/{card['id']}", json={
            "expected_revision": 1,
            "summary": "Updated identity",
            "timeline_states": [{"name": "after case", "description": "Leaves the bureau"}],
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["revision"], 2)
        self.assertEqual(updated.json()["summary"], "Updated identity")
        self.assertEqual(updated.json()["history_count"], 2)

        history = self.client.get(f"/cards/demo/{card['id']}/history")
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual([item["revision"] for item in history.json()["versions"]], [1, 2])

        stale = self.client.put(f"/cards/demo/{card['id']}", json={
            "expected_revision": 1,
            "summary": "stale",
        })
        self.assertEqual(stale.status_code, 409, stale.text)

    def test_shared_card_is_visible_cross_project_but_only_owner_edits(self):
        created = self.client.post("/cards/", json={
            "project_id": "demo",
            "kind": "style",
            "name": "House style",
            "scope": "shared",
            "summary": "Shared visual bible",
        })
        self.assertEqual(created.status_code, 200, created.text)
        card = created.json()
        other_list = self.client.get("/cards/other")
        self.assertEqual(other_list.status_code, 200, other_list.text)
        self.assertEqual(other_list.json()["cards"][0]["id"], card["id"])

        denied = self.client.put(f"/cards/other/{card['id']}", json={"summary": "not owner"})
        self.assertEqual(denied.status_code, 403, denied.text)

    def test_missing_linked_asset_is_rejected(self):
        response = self.client.post("/cards/", json={
            "project_id": "demo",
            "kind": "character",
            "name": "Missing",
            "linked_asset_id": "asset-nope",
        })
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
