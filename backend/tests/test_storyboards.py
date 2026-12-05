import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_storyboards


class StoryboardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        (self.project_dir / "shots.json").write_text(json.dumps([
            {"id": "shot-1", "name": "开场"},
            {"id": "shot-2", "name": "特写"},
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_storyboards.router, prefix="/storyboards")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_storyboards, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(routes_storyboards._BOARD_LOCKS.clear)

    def test_fixed_layout_has_stable_empty_slots(self):
        response = self.client.get("/storyboards/demo?layout_size=9")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["revision"], 0)
        self.assertEqual([cell["slot_id"] for cell in payload["cells"]], [f"slot-{index:02d}" for index in range(1, 10)])
        self.assertTrue(all(cell["shot_id"] is None for cell in payload["cells"]))
        self.assertFalse(payload["can_undo"])

        grid25 = self.client.get("/storyboards/demo?layout_size=25")
        self.assertEqual(grid25.status_code, 200, grid25.text)
        self.assertEqual(len(grid25.json()["cells"]), 25)

    def test_repeated_and_empty_cells_are_persistent_and_recoverable(self):
        initial = self.client.get("/storyboards/demo?layout_size=9").json()
        cells = initial["cells"]
        cells[0]["shot_id"] = "shot-1"
        cells[1]["shot_id"] = "shot-1"
        cells[2]["shot_id"] = "shot-2"
        saved = self.client.put("/storyboards/demo", json={
            "layout_size": 9,
            "expected_revision": 0,
            "cells": cells,
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)
        self.assertEqual([cell["shot_id"] for cell in saved.json()["cells"][:3]], ["shot-1", "shot-1", "shot-2"])
        self.assertTrue(saved.json()["can_undo"])

        cleared = saved.json()["cells"]
        cleared[1]["shot_id"] = None
        cleared_response = self.client.put("/storyboards/demo", json={
            "layout_size": 9,
            "expected_revision": 1,
            "cells": cleared,
        })
        self.assertEqual(cleared_response.status_code, 200, cleared_response.text)
        self.assertIsNone(cleared_response.json()["cells"][1]["shot_id"])

        undone = self.client.post("/storyboards/demo/undo", json={"layout_size": 9, "expected_revision": 2})
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual([cell["shot_id"] for cell in undone.json()["cells"][:3]], ["shot-1", "shot-1", "shot-2"])
        self.assertEqual(undone.json()["revision"], 3)

        stale = self.client.put("/storyboards/demo", json={
            "layout_size": 9,
            "expected_revision": 1,
            "cells": undone.json()["cells"],
        })
        self.assertEqual(stale.status_code, 409, stale.text)

        unknown = self.client.put("/storyboards/demo", json={
            "layout_size": 9,
            "expected_revision": 3,
            "cells": [{"slot_id": cell["slot_id"], "shot_id": "missing" if index == 0 else cell["shot_id"]}
                      for index, cell in enumerate(undone.json()["cells"])],
        })
        self.assertEqual(unknown.status_code, 422, unknown.text)

        persisted = self.client.get("/storyboards/demo?layout_size=9")
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual([cell["shot_id"] for cell in persisted.json()["cells"][:3]], ["shot-1", "shot-1", "shot-2"])


if __name__ == "__main__":
    unittest.main()
