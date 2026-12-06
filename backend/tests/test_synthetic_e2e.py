import base64
import shutil
import subprocess
import tempfile
import time
import unittest
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import (
    routes_assets,
    routes_audio,
    routes_export,
    routes_projects,
    routes_scenes,
    routes_screenplay,
    routes_shots,
    routes_timeline,
)
from core.drivers.base import (
    AudioDriver,
    AudioGenerationRequest,
    AudioGenerationResponse,
    DriverCategory,
    DriverInfo,
    GenerationStatus,
    ImageDriver,
    ImageGenerationRequest,
    ImageGenerationResponse,
    VideoDriver,
    VideoGenerationRequest,
    VideoGenerationResponse,
)
from core.logic import job_ledger


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
FIXTURE = Path(__file__).parents[2] / "examples" / "e2e-synthetic" / "synthetic_short.fountain"


class SyntheticImageDriver(ImageDriver):
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.requests: list[ImageGenerationRequest] = []
        self.responses: dict[str, ImageGenerationResponse] = {}

    @property
    def driver_id(self) -> str:
        return "synthetic_image"

    @property
    def driver_name(self) -> str:
        return "Synthetic Image Driver"

    @property
    def category(self) -> DriverCategory:
        return DriverCategory.LOCAL

    @property
    def supported_features(self) -> list[str]:
        return ["text_to_image", "image_to_image", "multi_reference"]

    def get_info(self) -> DriverInfo:
        return DriverInfo(
            driver_id=self.driver_id,
            display_name=self.driver_name,
            category=self.category,
            supported_features=self.supported_features,
            max_width=4096,
            max_height=4096,
            max_reference_images=3,
            supports_loras=True,
        )

    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResponse:
        self.requests.append(request)
        job_id = f"synthetic-image-{len(self.requests)}"
        output = self.output_dir / f"{job_id}.png"
        output.write_bytes(PNG_BYTES)
        response = ImageGenerationResponse(
            job_id=job_id,
            status=GenerationStatus.COMPLETED,
            image_paths=[str(output)],
            metadata={"workflow_hash": "synthetic-workflow", "samplers": [{"cfg": 1.0, "steps": 4}]},
        )
        self.responses[job_id] = response
        return response

    async def check_status(self, job_id: str) -> ImageGenerationResponse:
        return self.responses[job_id]


class SyntheticVideoDriver(VideoDriver):
    def __init__(self):
        self.fail_next = True
        self.requests: list[VideoGenerationRequest] = []
        self.responses: dict[str, VideoGenerationResponse] = {}

    @property
    def driver_id(self) -> str:
        return "synthetic_video"

    @property
    def driver_name(self) -> str:
        return "Synthetic Video Driver"

    @property
    def category(self) -> DriverCategory:
        return DriverCategory.LOCAL

    @property
    def supported_features(self) -> list[str]:
        return ["text_to_video", "image_to_video", "first_last_frame"]

    @property
    def max_duration_seconds(self) -> float:
        return 10.0

    def get_info(self) -> DriverInfo:
        return DriverInfo(
            driver_id=self.driver_id,
            display_name=self.driver_name,
            category=self.category,
            supported_features=self.supported_features,
            max_duration_seconds=10.0,
            resolution_tiers=["native", "fast"],
            max_reference_images=1,
            max_total_references=2,
        )

    async def generate(self, request: VideoGenerationRequest) -> VideoGenerationResponse:
        self.requests.append(request)
        job_id = f"synthetic-video-{len(self.requests)}"
        if self.fail_next:
            self.fail_next = False
            response = VideoGenerationResponse(
                job_id=job_id,
                status=GenerationStatus.FAILED,
                error_message="Synthetic transient provider failure",
            )
        else:
            response = VideoGenerationResponse(
                job_id=job_id,
                status=GenerationStatus.COMPLETED,
                video_url="synthetic://video-output",
                metadata={"workflow_hash": "synthetic-video-workflow"},
            )
        self.responses[job_id] = response
        return response

    async def check_status(self, job_id: str) -> VideoGenerationResponse:
        response = self.responses[job_id]
        if response.status == GenerationStatus.COMPLETED:
            return response
        return response

    async def download(self, job_id: str, output_dir: str) -> str:
        return ""


class SyntheticAudioDriver(AudioDriver):
    def __init__(self, audio_path: Path):
        self.audio_path = audio_path
        self.requests: list[AudioGenerationRequest] = []

    @property
    def driver_id(self) -> str:
        return "synthetic_audio"

    @property
    def driver_name(self) -> str:
        return "Synthetic Audio Driver"

    @property
    def category(self) -> DriverCategory:
        return DriverCategory.LOCAL

    @property
    def supports_voice_cloning(self) -> bool:
        return False

    @property
    def supported_languages(self) -> list[str]:
        return ["en"]

    async def generate_speech(self, request: AudioGenerationRequest) -> AudioGenerationResponse:
        self.requests.append(request)
        return AudioGenerationResponse(
            job_id="synthetic-audio-driver-job",
            status=GenerationStatus.COMPLETED,
            audio_path=str(self.audio_path),
            metadata={"workflow_hash": "synthetic-audio-workflow"},
        )

    async def check_status(self, job_id: str) -> AudioGenerationResponse:
        return AudioGenerationResponse(
            job_id=job_id,
            status=GenerationStatus.COMPLETED,
            audio_path=str(self.audio_path),
        )


class ProcessingSyntheticAudioDriver(AudioDriver):
    """Small async driver whose internal job id differs from the route id."""

    @property
    def driver_id(self) -> str:
        return "processing_audio"

    @property
    def driver_name(self) -> str:
        return "Processing Synthetic Audio Driver"

    @property
    def category(self) -> DriverCategory:
        return DriverCategory.LOCAL

    @property
    def supports_voice_cloning(self) -> bool:
        return False

    @property
    def supported_languages(self) -> list[str]:
        return ["en"]

    def __init__(self):
        self.checked_job_ids: list[str] = []

    async def generate_speech(self, request: AudioGenerationRequest) -> AudioGenerationResponse:
        return AudioGenerationResponse(
            job_id="processing-audio-driver-job",
            status=GenerationStatus.PROCESSING,
            metadata={"workflow_hash": "processing-audio-workflow"},
        )

    async def check_status(self, job_id: str) -> AudioGenerationResponse:
        self.checked_job_ids.append(job_id)
        if job_id != "processing-audio-driver-job":
            return AudioGenerationResponse(
                job_id=job_id,
                status=GenerationStatus.FAILED,
                error_message=f"unexpected driver job id: {job_id}",
            )
        return AudioGenerationResponse(
            job_id=job_id,
            status=GenerationStatus.COMPLETED,
            audio_url="/assets/async-audio.mp3",
        )


@asynccontextmanager
async def render_lifespan(app):
    await routes_timeline.resume_saved_timeline_renders()
    try:
        yield
    finally:
        await routes_timeline.shutdown_timeline_renders()


class SyntheticEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg"):
            raise unittest.SkipTest("LTV-81 synthetic export requires FFmpeg")

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.ledger = self.root / "ledger"
        self.render_state = self.root / "timeline-renders"
        self.video_jobs = self.root / "video-jobs"
        self.output_dir = self.root / "driver-output"
        self.output_dir.mkdir(parents=True)
        self.vault.mkdir()

        self.synthetic_video = self.root / "synthetic-source.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                "-i", "color=c=red:s=64x48:r=8:d=1", "-pix_fmt", "yuv420p",
                str(self.synthetic_video),
            ],
            check=True,
        )
        self.synthetic_audio = self.root / "synthetic-source.wav"
        with wave.open(str(self.synthetic_audio), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b"\x00\x00" * 8000)

        self.image_driver = SyntheticImageDriver(self.output_dir)
        self.video_driver = SyntheticVideoDriver()
        self.audio_driver = SyntheticAudioDriver(self.synthetic_audio)

        def temp_upsert(*args, **kwargs):
            kwargs["root"] = self.ledger
            return job_ledger.upsert_job(*args, **kwargs)

        def temp_read(*args, **kwargs):
            kwargs["root"] = self.ledger
            return job_ledger.read_job(*args, **kwargs)

        self.patches = [
            patch.object(routes_projects, "VAULT_DIR", self.vault),
            patch.object(routes_screenplay, "VAULT_DIR", self.vault),
            patch.object(routes_assets, "VAULT_DIR", self.vault),
            patch.object(routes_scenes, "VAULT_DIR", self.vault),
            patch.object(routes_shots, "VAULT_DIR", self.vault),
            patch.object(routes_shots, "VIDEO_JOB_STATE_DIR", self.video_jobs),
            patch.object(routes_audio, "VAULT_DIR", self.vault),
            patch.object(routes_timeline, "VAULT_DIR", self.vault),
            patch.object(routes_timeline, "RENDER_STATE_DIR", self.render_state),
            patch.object(routes_export, "VAULT_DIR", self.vault),
            patch.object(routes_shots, "get_image_driver", lambda model_id: self.image_driver if model_id == "synthetic_image" else None),
            patch.object(routes_shots, "get_video_driver", lambda model_id: self.video_driver if model_id == "synthetic_video" else None),
            patch.object(routes_audio, "get_audio_driver", lambda model_id: self.audio_driver if model_id == "synthetic_audio" else None),
            patch.object(routes_shots, "upsert_job", temp_upsert),
            patch.object(routes_shots, "read_job", temp_read),
            patch.object(routes_audio, "upsert_job", temp_upsert),
            patch.object(routes_timeline, "upsert_job", temp_upsert),
            patch.object(routes_assets, "_auto_analyze_asset", self._skip_asset_analysis),
            patch.object(routes_shots, "_download_video_to_vault", self._save_synthetic_video),
            patch.object(routes_shots, "_extract_first_frame", self._write_synthetic_frame),
            patch.object(routes_shots, "_extract_last_frame", self._write_synthetic_frame),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])
        self.addCleanup(self.temp_dir.cleanup)
        routes_audio._audio_jobs.clear()
        routes_audio._audio_status_inflight.clear()
        routes_shots._video_jobs.clear()
        routes_timeline._render_tasks.clear()

        self.app = FastAPI(lifespan=render_lifespan)
        self.app.include_router(routes_projects.router, prefix="/api/projects")
        self.app.include_router(routes_screenplay.router, prefix="/api/screenplay")
        self.app.include_router(routes_assets.router, prefix="/api/assets")
        self.app.include_router(routes_scenes.router, prefix="/api/scenes")
        self.app.include_router(routes_shots.router, prefix="/api/shots")
        self.app.include_router(routes_audio.router, prefix="/api/audio")
        self.app.include_router(routes_timeline.router, prefix="/api/timeline")
        self.app.include_router(routes_export.router, prefix="/api/export")

    async def _skip_asset_analysis(self, project_id: str, asset_id: str, image_path: str):
        return None

    async def _save_synthetic_video(self, project_id: str, shot_id: str, video_url: str, take_id: str) -> str:
        target = self.vault / project_id / "shots" / shot_id / f"take_{take_id}.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.synthetic_video.read_bytes())
        return f"/assets/{project_id}/shots/{shot_id}/{target.name}"

    def _write_synthetic_frame(self, video_path: str, output_path: Path) -> bool:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(PNG_BYTES)
        return True

    def _create_project_and_import(self, client: TestClient) -> tuple[str, dict, list[dict]]:
        created = client.post("/api/projects", json={"name": "Synthetic E2E", "description": "repeatable fixture"})
        self.assertEqual(created.status_code, 200, created.text)
        project_id = created.json()["id"]
        screenplay = FIXTURE.read_text(encoding="utf-8")

        preview = client.post("/api/screenplay/preview", json={"project_id": project_id, "text": screenplay})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertGreaterEqual(preview.json()["scene_count"], 1)
        imported = client.post("/api/screenplay/import", json={
            "project_id": project_id,
            "text": screenplay,
            "create_character_assets": True,
            "create_location_assets": True,
        })
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["status"], "ok")

        project_dir = self.vault / project_id
        source_image = project_dir / "synthetic-reference.png"
        source_image.write_bytes(PNG_BYTES)
        assets = client.get(f"/api/assets/{project_id}")
        self.assertEqual(assets.status_code, 200, assets.text)
        self.assertGreaterEqual(len(assets.json()), 2)
        for asset in assets.json():
            saved = client.post("/api/assets/save-generated", json={
                "project_id": project_id,
                "asset_id": asset["id"],
                "image_url": f"/assets/{project_id}/synthetic-reference.png",
                "asset_type": asset["type"],
                "name": asset["name"],
                "prompt": f"Synthetic reference for {asset['name']}",
            })
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertTrue(saved.json()["primary_image"])

        scenes = client.get(f"/api/scenes/{project_id}")
        self.assertEqual(scenes.status_code, 200, scenes.text)
        scene = scenes.json()[0]
        breakdown = scene.get("script_breakdown") or []
        self.assertGreaterEqual(len(breakdown), 2)
        shots = []
        for index, item in enumerate(breakdown):
            response = client.post("/api/shots", json={
                "project_id": project_id,
                "scene_id": scene["id"],
                "name": item.get("name") or f"Synthetic shot {index + 1}",
                "shot_type": item.get("shot_type") or "medium",
                "description": item.get("description") or "Synthetic shot",
                "script_breakdown_index": index,
                "planned_video_duration_seconds": 1.0,
            })
            self.assertEqual(response.status_code, 200, response.text)
            shots.append(response.json())
        self.assertEqual(len(client.get(f"/api/shots/{project_id}").json()), len(shots))
        self.assertTrue(any(shot.get("assets") for shot in shots), "screenplay assets should be bound to draft shots")
        return project_id, scene, shots

    def _generate_frames(self, client: TestClient, project_id: str, shots: list[dict]) -> list[dict]:
        result = []
        for index, shot in enumerate(shots):
            response = client.post("/api/shots/frame", json={
                "shot_id": shot["id"],
                "prompt": f"Synthetic storyboard frame {index + 1}",
                "model_id": "synthetic_image",
                "width": 256,
                "height": 256,
                "seed": 100 + index,
                "steps": 4,
            })
            self.assertEqual(response.status_code, 200, response.text)
            payload = response.json()
            self.assertEqual(payload["status"], "completed")
            self.assertEqual(len(payload["image_paths"]), 1)

            frame_url = f"/assets/{project_id}/shots/{shot['id']}/frame.png"
            frame_path = self.vault / project_id / "shots" / shot["id"] / "frame.png"
            frame_path.parent.mkdir(parents=True, exist_ok=True)
            frame_path.write_bytes(PNG_BYTES)
            bound = client.put(f"/api/shots/{project_id}/{shot['id']}", json={
                "frame_image_path": frame_url,
                "status": "frame_generated",
            })
            self.assertEqual(bound.status_code, 200, bound.text)
            result.append(bound.json())
        return result

    def _generate_video_with_single_retry(self, client: TestClient, project_id: str, shot: dict) -> dict:
        request = {
            "project_id": project_id,
            "shot_id": shot["id"],
            "prompt": "Synthetic camera move toward the signal lamp",
            "model_id": "synthetic_video",
            "mode": "i2v",
            "duration_seconds": 1.0,
            "resolution": "native",
            "first_frame_path": shot["frame_image_path"],
            "skip_continuity": True,
        }
        failed = client.post("/api/shots/video", json=request)
        self.assertEqual(failed.status_code, 200, failed.text)
        self.assertEqual(failed.json()["status"], "failed")
        self.assertIn("transient", failed.json()["error_message"])

        submitted = client.post("/api/shots/video", json=request)
        self.assertEqual(submitted.status_code, 200, submitted.text)
        self.assertEqual(submitted.json()["status"], "completed")
        job_id = submitted.json()["job_id"]
        completed = client.get(f"/api/shots/video/status/{job_id}?model_id=synthetic_video")
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["status"], "completed")
        refreshed = client.get(f"/api/shots/{project_id}/{shot['id']}")
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["status"], "video_generated")
        self.assertTrue(refreshed.json()["video_clip_path"])
        self.assertEqual(len(refreshed.json()["video_takes"]), 1)
        return refreshed.json()

    def test_audio_status_uses_driver_job_id_for_async_driver(self):
        driver = ProcessingSyntheticAudioDriver()
        with patch.object(
            routes_audio,
            "get_audio_driver",
            lambda model_id: driver if model_id == "processing_audio" else None,
        ), TestClient(self.app) as client:
            started = client.post("/api/audio/job", json={
                "project_id": "async-audio-project",
                "clip_name": "async-dialogue",
                "text": "The async job is ready.",
                "generator": "processing_audio",
            })
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()["status"], "processing")

            status = client.get(f"/api/audio/status/{started.json()['job_id']}")
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["status"], "completed")
            self.assertEqual(status.json()["audio_url"], "/assets/async-audio.mp3")
            self.assertEqual(driver.checked_job_ids, ["processing-audio-driver-job"])

    def test_synthetic_production_flow_reaches_timeline_and_exports(self):
        with TestClient(self.app) as client:
            project_id, scene, shots = self._create_project_and_import(client)
            shots = self._generate_frames(client, project_id, shots)
            shots[0] = self._generate_video_with_single_retry(client, project_id, shots[0])

            second_video = client.post("/api/shots/video", json={
                "project_id": project_id,
                "shot_id": shots[1]["id"],
                "prompt": "Synthetic close shot of the green indicator",
                "model_id": "synthetic_video",
                "mode": "i2v",
                "duration_seconds": 1.0,
                "resolution": "native",
                "first_frame_path": shots[1]["frame_image_path"],
                "skip_continuity": True,
            })
            self.assertEqual(second_video.status_code, 200, second_video.text)
            second_status = client.get(f"/api/shots/video/status/{second_video.json()['job_id']}?model_id=synthetic_video")
            self.assertEqual(second_status.status_code, 200, second_status.text)
            shots[1] = client.get(f"/api/shots/{project_id}/{shots[1]['id']}").json()

            audio = client.post("/api/audio/job", json={
                "project_id": project_id,
                "clip_name": "dialogue",
                "text": "The test is ready.",
                "language": "en",
                "generator": "synthetic_audio",
                "duration_seconds": 1.0,
            })
            self.assertEqual(audio.status_code, 200, audio.text)
            audio_job = client.get(f"/api/audio/status/{audio.json()['job_id']}")
            self.assertEqual(audio_job.status_code, 200, audio_job.text)
            self.assertEqual(audio_job.json()["status"], "completed")
            audio_url = audio_job.json()["audio_url"]

            timeline = {
                "projectId": project_id,
                "fps": 8,
                "format": {"aspectRatio": "16:9", "width": 64, "height": 48},
                "videoTracks": [{"id": "video-1", "clips": [{
                    "id": "clip-1", "name": "Synthetic shot 1", "sourceUrl": shots[0]["video_clip_path"],
                    "sourceType": "video", "startTime": 0, "mediaDurationSeconds": 1.0,
                    "trimInSeconds": 0, "trimOutSeconds": 1.0,
                }]}],
                "audioTracks": [{"id": "audio-1", "clips": [{
                    "id": "audio-1", "name": "Synthetic dialogue", "sourceUrl": audio_url,
                    "startTime": 0, "mediaDurationSeconds": 1.0,
                    "trimInSeconds": 0, "trimOutSeconds": 1.0,
                }]}],
                "subtitleTracks": [],
            }
            saved = client.put(f"/api/timeline/{project_id}", json=timeline)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(client.get(f"/api/timeline/{project_id}").json()["projectId"], project_id)

            edl = client.get(f"/api/export/{project_id}/edl")
            xml = client.get(f"/api/export/{project_id}/xml")
            self.assertEqual(edl.status_code, 200, edl.text)
            self.assertEqual(xml.status_code, 200, xml.text)
            self.assertIn("Synthetic shot 1", edl.text)
            self.assertIn("<xmeml", xml.text)

            accepted = client.post(f"/api/timeline/{project_id}/render", json=timeline)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            deadline = time.monotonic() + 15
            render = accepted.json()
            while time.monotonic() < deadline:
                render = client.get(f"/api/timeline/{project_id}/render").json()
                if render["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.05)
            self.assertEqual(render["status"], "completed", render)
            self.assertGreater(render["file_size"], 0)
            render_file = self.vault / render["video_url"].removeprefix("/assets/")
            self.assertTrue(render_file.is_file())
            self.assertEqual(len(client.get(f"/api/timeline/{project_id}/renders").json()["renders"]), 1)

    def test_reimport_is_repeatable_and_duplicate_is_explicit(self):
        with TestClient(self.app) as client:
            project_id, _, _ = self._create_project_and_import(client)
            screenplay = FIXTURE.read_text(encoding="utf-8")
            duplicate = client.post("/api/screenplay/import", json={"project_id": project_id, "text": screenplay})
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertEqual(duplicate.json()["status"], "already_imported")
            allowed = client.post("/api/screenplay/import", json={
                "project_id": project_id, "text": screenplay, "allow_duplicate": True,
            })
            self.assertEqual(allowed.status_code, 200, allowed.text)
            self.assertEqual(allowed.json()["status"], "ok")
            self.assertEqual(len(client.get(f"/api/scenes/{project_id}").json()), 2)


if __name__ == "__main__":
    unittest.main()
