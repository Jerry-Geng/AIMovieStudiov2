import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_previs


class PrevisApplyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        project = self.vault / "demo"
        project.mkdir()
        (project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1",
                "name": "办公室推近",
                "generation_recipe": {"prompt": "Ada enters", "params": {"seed": 7}},
                "camera_movement": {"preset": "static"},
            },
        ]), encoding="utf-8")

        app = FastAPI()
        app.include_router(routes_previs.router, prefix="/previs")
        self.client = TestClient(app)
        self.vault_patch = patch.object(routes_previs, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def test_apply_persists_scene_asset_bindings_lights_and_motion_reference(self):
        response = self.client.post("/previs/demo/apply", json={
            "shot_id": "shot-1",
            "motion_reference_path": "/assets/demo/videos/previs.mp4",
            "scene": {
                "version": 2,
                "proxies": [{"id": "proxy-1", "kind": "character", "label": "Ada"}],
                "proxyAssetBindings": {"proxy-1": "asset-ada"},
                "lights": [{"id": "light-1", "kind": "directional", "intensity": 1.1}],
                "trajectory": {"preset": "dolly"},
                "durationFrames": 120,
                "fps": 24,
                "cameraChannels": {},
            },
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["camera_movement"]["preset"], "dolly_in")

        shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        shot = shots[0]
        params = shot["generation_recipe"]["params"]
        self.assertEqual(params["seed"], 7)
        self.assertEqual(params["previs"]["proxyAssetBindings"]["proxy-1"], "asset-ada")
        self.assertEqual(params["previs"]["lights"][0]["id"], "light-1")
        self.assertEqual(params["previs_reference_video_path"], "/assets/demo/videos/previs.mp4")
        self.assertEqual(shot["previs_reference"]["scene_version"], 2)

    def test_rejects_cross_project_or_traversal_motion_reference_without_mutation(self):
        response = self.client.post("/previs/demo/apply", json={
            "shot_id": "shot-1",
            "motion_reference_path": "/assets/other/videos/previs.mp4",
            "scene": {"version": 2},
        })
        self.assertEqual(response.status_code, 422, response.text)
        shots = json.loads((self.vault / "demo" / "shots.json").read_text(encoding="utf-8"))
        self.assertNotIn("previs_reference", shots[0])


if __name__ == "__main__":
    unittest.main()
