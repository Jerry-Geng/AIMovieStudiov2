import asyncio
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_timeline as timeline_api


@asynccontextmanager
async def render_lifespan(app):
    await timeline_api.resume_saved_timeline_renders()
    try:
        yield
    finally:
        await timeline_api.shutdown_timeline_renders()


class TimelineRenderRecoveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.vault = root / "assets"
        self.state_dir = root / "state"
        overrides = patch.multiple(timeline_api, VAULT_DIR=self.vault, RENDER_STATE_DIR=self.state_dir)
        overrides.start()
        self.addCleanup(overrides.stop)

        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        frame = self.project / "synthetic.ppm"
        frame.write_bytes(b"P6\n16 16\n255\n" + bytes([220, 10, 40]) * 256)
        self.timeline = {
            "videoTracks": [{"clips": [{
                "sourceUrl": "/assets/film/synthetic.ppm",
                "sourceType": "asset_image",
                "startTime": 0,
                "mediaDurationSeconds": 1.25,
            }]}],
            "audioTracks": [],
            "format": {"width": 64, "height": 48},
            "fps": 8,
        }
        self.app = FastAPI(lifespan=render_lifespan)
        self.app.include_router(timeline_api.router)

    def wait_for_status(self, client, expected):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = client.get("/film/render").json()
            if job["status"] == expected:
                return job
            if job["status"] == "failed":
                self.fail(job["error_message"])
            time.sleep(0.02)
        self.fail(f"Expected {expected} but got {job}")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_interrupted_render_recovers_from_snapshot(self):
        encoding_started = threading.Event()

        async def pause_encoding(cmd):
            Path(cmd[-1]).write_bytes(b"incomplete output")
            encoding_started.set()
            await asyncio.Event().wait()

        initial = self.timeline
        with patch.object(timeline_api, "_encode_mp4", pause_encoding), TestClient(self.app) as client:
            self.assertIsNone(client.get("/film/render").json())
            accepted = client.post("/film/render", json=initial)
            self.assertEqual(accepted.status_code, 200)
            job = accepted.json()
            job_id = job["job_id"]
            self.assertNotIn("timeline", job)
            self.wait_for_status(client, "processing")
            self.assertTrue(encoding_started.wait(timeout=5))
            duplicate = client.post("/film/render?preset=720p", json=initial).json()
            self.assertEqual(duplicate["job_id"], job_id)
            self.assertEqual(duplicate["preset"], "source")
            self.assertEqual(client.get(f"/other/render/{job_id}").status_code, 404)
            self.assertEqual(client.get("/film/renders").json()["renders"], [])
            client.put("/film", json={"videoTracks": []}).raise_for_status()

        checkpoint = self.state_dir / "film" / f"{job_id}.json"
        self.assertEqual(json.loads(checkpoint.read_text())["timeline"], initial)
        self.assertEqual(list((self.project / "renders").iterdir()), [])

        with TestClient(self.app) as client:
            completed = self.wait_for_status(client, "completed")
            self.assertEqual(completed["job_id"], job_id)
            output = self.vault / completed["video_url"].removeprefix("/assets/")
            self.assertEqual(completed["file_size"], output.stat().st_size)
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output),
            ]))
            self.assertEqual((info["streams"][0]["width"], info["streams"][0]["height"]), (64, 48))
            self.assertAlmostEqual(float(info["format"]["duration"]), 1.25)
            self.assertEqual(len(client.get("/film/renders").json()["renders"]), 1)
            self.assertNotIn("timeline", json.loads(checkpoint.read_text()))

        with TestClient(self.app) as client:
            self.assertEqual(client.get(f"/film/render/{job_id}").json(), completed)
            self.assertEqual(client.get("/film/render").json(), completed)

    def test_failed_job_keeps_error_and_can_be_replaced(self):
        self.timeline["videoTracks"][0]["clips"][0]["sourceUrl"] = "/assets/film/missing.ppm"
        with TestClient(self.app) as client:
            client.put("/film", json=self.timeline).raise_for_status()
            first_id = client.post("/film/render").json()["job_id"]
            failed = self.wait_for_status(client, "failed")
            self.assertEqual(failed["job_id"], first_id)
            self.assertIn("No valid video or audio clips", failed["error_message"])
            self.assertEqual(client.get("/film/renders").json()["renders"], [])

        with TestClient(self.app) as client:
            self.assertEqual(client.get("/film/render").json(), failed)
            second_id = client.post("/film/render").json()["job_id"]
            self.assertNotEqual(first_id, second_id)
            self.wait_for_status(client, "failed")
            self.assertEqual(client.get(f"/film/render/{first_id}").json(), failed)
