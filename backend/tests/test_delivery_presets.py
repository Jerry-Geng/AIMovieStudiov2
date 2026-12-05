import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_delivery_presets
from api import routes_timeline


class DeliveryPresetsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        self.vault_patch = patch.object(routes_delivery_presets, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        app = FastAPI()
        app.include_router(routes_delivery_presets.router, prefix="/presets")
        self.client = TestClient(app)
        self.addCleanup(self.temp_dir.cleanup)

    def test_builtin_presets_cover_master_social_and_legacy_exports(self):
        response = self.client.get("/presets/film")
        self.assertEqual(response.status_code, 200, response.text)
        ids = {item["id"] for item in response.json()["presets"]}
        self.assertTrue({"source", "master_landscape", "social_vertical", "social_square", "trailer_landscape"}.issubset(ids))

    def test_custom_preset_crud_is_project_scoped(self):
        created = self.client.post("/presets/film", json={
            "preset_id": "portrait_clean",
            "name": "Portrait clean",
            "category": "custom",
            "width": 1080,
            "height": 1920,
            "aspect_ratio": "9:16",
            "fps_mode": "fixed",
            "fps": 30,
            "subtitle_mode": "none",
            "container": "mp4",
        })
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["id"], "portrait_clean")
        saved = json.loads((self.project / "delivery_presets.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["presets"][0]["width"], 1080)

        updated = self.client.put("/presets/film/portrait_clean", json={
            "name": "Portrait final", "width": 1080, "height": 1920, "fps_mode": "fixed", "fps": 25,
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["fps"], 25)
        deleted = self.client.delete("/presets/film/portrait_clean")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.client.get("/presets/film").json()["presets"][-1]["id"], "trailer_landscape")

    def test_render_resolves_custom_dimensions_and_source_fps(self):
        (self.project / "delivery_presets.json").write_text(json.dumps({"version": 1, "presets": [{
            "id": "custom_master", "name": "Custom master", "width": 1440, "height": 810,
            "aspect_ratio": "16:9", "fps_mode": "source", "fps": 60, "container": "mov",
            "video_codec": "libx264", "video_preset": "slow", "crf": 17,
            "audio_codec": "aac", "audio_bitrate": "320k", "audio_sample_rate": 48000,
            "audio_channels": 2, "pixel_format": "yuv420p", "subtitle_mode": "none",
        }]}), encoding="utf-8")
        timeline = {"format": {"width": 1920, "height": 1080}, "fps": 25}
        resolved = routes_timeline.resolve_delivery_preset("film", "custom_master", timeline, self.vault)
        self.assertEqual(resolved["width"], 1440)
        self.assertEqual(resolved["height"], 810)
        self.assertEqual(resolved["fps"], 25)
        self.assertEqual(resolved["container"], "mov")

    def test_ffmpeg_command_uses_delivery_encoding_settings(self):
        frame = self.project / "synthetic.ppm"
        frame.write_bytes(b"P6\n16 16\n255\n" + bytes([220, 10, 40]) * 256)
        with patch.object(routes_timeline, "VAULT_DIR", self.vault):
            command = routes_timeline._build_ffmpeg_command(
                [{"sourceUrl": "/assets/film/synthetic.ppm", "sourceType": "asset_image", "startTime": 0, "mediaDurationSeconds": 1}],
                [], str(self.project / "output.mov"), 1440, 810, 25,
                output_settings={"container": "mov", "video_codec": "libx264", "video_preset": "slow", "crf": 17, "pixel_format": "yuv420p"},
            )
        self.assertIn("-c:v", command)
        self.assertEqual(command[command.index("-c:v") + 1], "libx264")
        self.assertEqual(command[command.index("-crf") + 1], "17")
        self.assertEqual(command[command.index("-f") + 1], "mov")


if __name__ == "__main__":
    unittest.main()
