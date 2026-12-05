import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_subtitles
from api import routes_timeline


class SubtitleRoutesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        self.other_project = self.vault / "other"
        self.other_project.mkdir(parents=True)
        (self.other_project / "audio.wav").write_bytes(b"other")
        routes_subtitles._PROJECT_LOCKS.clear()
        self.vault_patch = patch.object(routes_subtitles, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)
        app = FastAPI()
        app.include_router(routes_subtitles.router, prefix="/subtitles")
        self.client = TestClient(app)

    def test_srt_import_lists_track_and_exports_vtt(self):
        srt = """1
00:00:01,000 --> 00:00:02,500
<v Alice>Hello\nworld</v>

2
00:00:03,000 --> 00:00:04,000
Second line
"""
        imported = self.client.post("/subtitles/film/import", json={
            "format": "srt", "text": srt, "name": "对白", "language": "zh-CN",
        })
        self.assertEqual(imported.status_code, 201, imported.text)
        track = imported.json()
        self.assertEqual(track["source"], "import:srt")
        self.assertEqual(track["cues"][0]["speaker"], "Alice")
        self.assertEqual(track["cues"][0]["startTime"], 1.0)

        listed = self.client.get("/subtitles/film")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item["id"] for item in listed.json()["tracks"]], [track["id"]])
        self.assertEqual(listed.json()["style"]["template"], "classic")

        exported = self.client.get("/subtitles/film/export", params={"track_id": track["id"], "format": "vtt"})
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertIn("WEBVTT", exported.text)
        self.assertIn("Alice: Hello", exported.text)
        self.assertIn("00:00:01.000 --> 00:00:02.500", exported.text)

    def test_track_update_and_timing_correction_are_persisted(self):
        created = self.client.post("/subtitles/film/tracks", json={
            "name": "手工", "language": "und", "cues": [
                {"startTime": 2, "endTime": 4, "text": "原始"},
            ],
        })
        self.assertEqual(created.status_code, 201, created.text)
        track_id = created.json()["id"]

        updated = self.client.put(f"/subtitles/film/tracks/{track_id}", json={
            "name": "修订", "cues": [{"startTime": 1, "endTime": 2, "text": "修改"}],
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["name"], "修订")

        corrected = self.client.post(f"/subtitles/film/tracks/{track_id}/timing", json={
            "offsetSeconds": 0.5, "scale": 2,
        })
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(corrected.json()["cues"][0]["startTime"], 2.5)
        self.assertEqual(corrected.json()["cues"][0]["endTime"], 4.5)

        saved = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["subtitleTracks"][0]["name"], "修订")

    def test_transcription_creates_word_timed_track_without_exposing_media(self):
        media = self.project / "dialogue.wav"
        media.write_bytes(b"synthetic audio placeholder")
        segments = [{
            "startTime": 0.25,
            "endTime": 1.75,
            "text": "你好",
            "speaker": "A",
            "words": [{"start": 0.25, "end": 0.8, "word": "你"}],
        }]
        with patch.object(routes_subtitles, "_transcribe_media_sync", return_value=segments) as transcriber:
            response = self.client.post("/subtitles/film/transcribe", json={
                "sourceUrl": "/assets/film/dialogue.wav", "language": "zh", "model": "test-model",
            })
        self.assertEqual(response.status_code, 201, response.text)
        transcriber.assert_called_once()
        body = response.json()
        self.assertEqual(body["track"]["source"], "transcription")
        self.assertEqual(body["track"]["cues"][0]["speaker"], "A")
        self.assertEqual(body["track"]["cues"][0]["words"][0]["word"], "你")
        self.assertEqual(body["source_url"], "/assets/film/dialogue.wav")

    def test_transcription_rejects_media_from_another_project(self):
        response = self.client.post("/subtitles/film/transcribe", json={
            "sourceUrl": "/assets/other/audio.wav",
        })
        self.assertEqual(response.status_code, 403, response.text)

    def test_delete_track(self):
        created = self.client.post("/subtitles/film/tracks", json={"name": "待删"})
        self.assertEqual(created.status_code, 201, created.text)
        track_id = created.json()["id"]
        deleted = self.client.delete(f"/subtitles/film/tracks/{track_id}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.client.get("/subtitles/film").json()["tracks"], [])

    def test_style_is_shared_by_timeline_preview_data_and_ass_export(self):
        response = self.client.put("/subtitles/film/style", json={
            "template": "boxed",
            "fontFamily": "Test Font",
            "fontSize": 36,
            "position": "top",
            "backgroundOpacity": 0.8,
            "offsetSeconds": 0.5,
            "marginPercent": 10,
        })
        self.assertEqual(response.status_code, 200, response.text)
        style = response.json()
        self.assertEqual(style["template"], "boxed")
        self.assertEqual(style["position"], "top")
        self.assertEqual(style["offsetSeconds"], 0.5)
        self.assertEqual(self.client.get("/subtitles/film/style").json(), style)

        saved = json.loads((self.project / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["subtitleStyle"], style)
        ass = routes_timeline._subtitle_ass_file([
            {"enabled": True, "cues": [{"startTime": 1, "endTime": 2, "text": "Styled"}]},
        ], self.project, "styled", style)
        self.assertIsNotNone(ass)
        try:
            text = ass.read_text(encoding="utf-8")
            self.assertIn("Style: Default,Test Font,36", text)
            self.assertIn(",8,192,192,108,1", text)
            self.assertIn("Dialogue: 0,0:00:01.50,0:00:02.50", text)
        finally:
            ass.unlink(missing_ok=True)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Requires FFmpeg")
    def test_enabled_subtitles_are_added_to_timeline_ffmpeg_graph(self):
        frame = self.project / "synthetic.ppm"
        frame.write_bytes(b"P6\n16 16\n255\n" + bytes([220, 10, 40]) * 256)
        output = self.project / "subtitle-render.mp4"
        subtitle_file = routes_timeline._subtitle_ass_file([
            {"enabled": True, "cues": [{"startTime": 0, "endTime": 1, "text": "Hello", "speaker": "A"}]},
        ], self.project, "test")
        self.assertIsNotNone(subtitle_file)
        try:
            with patch.object(routes_timeline, "VAULT_DIR", self.vault):
                command = routes_timeline._build_ffmpeg_command(
                    [{
                        "sourceUrl": "/assets/film/synthetic.ppm",
                        "sourceType": "asset_image",
                        "startTime": 0,
                        "mediaDurationSeconds": 1,
                    }],
                    [],
                    str(output),
                    64,
                    48,
                    8,
                    str(subtitle_file),
                )
            graph = command[command.index("-filter_complex") + 1]
            self.assertIn("subtitles=filename=", graph)
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertGreater(output.stat().st_size, 0)
        finally:
            subtitle_file.unlink(missing_ok=True)

