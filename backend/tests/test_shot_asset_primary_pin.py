import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from api import routes_assets, routes_scenes, routes_shots
from core.drivers.base import GenerationStatus


class ShotAssetPrimaryPinTest(unittest.IsolatedAsyncioTestCase):
    shot_url = "/shots/demo/shot"
    pin_url = shot_url + "/assets/cast/primary-version"
    old = "/assets/demo/cast/one.png"
    current = "/assets/demo/cast/two.png"
    sheet = "/assets/demo/cast/sheet.png"

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        (self.vault / "demo" / "cast").mkdir(parents=True)
        for filename in ("one.png", "two.png", "sheet.png"):
            # No actual model or image decode is used by these route tests.
            (self.vault / "demo" / "cast" / filename).touch()
        for module in (routes_assets, routes_scenes, routes_shots):
            override = patch.object(module, "VAULT_DIR", self.vault)
            override.start()
            self.addCleanup(override.stop)
        lock = patch.object(routes_shots, "_vault_lock", asyncio.Lock())
        lock.start()
        self.addCleanup(lock.stop)
        self.video_jobs = AsyncMock()
        self.generate = AsyncMock(return_value=SimpleNamespace(
            status=GenerationStatus.PENDING, job_id="test-job", metadata={},
            model_dump=lambda: {"status": GenerationStatus.PENDING.value, "job_id": "test-job"},
        ))
        self.info = SimpleNamespace(
            max_reference_images=3, supported_features=["reference_to_video"], resolution_tiers=["native"],
        )
        driver = SimpleNamespace(get_info=lambda: self.info, generate=self.generate)
        drivers = patch.multiple(
            routes_shots, get_image_driver=lambda _: driver, get_video_driver=lambda _: driver,
            _register_video_job=self.video_jobs,
        )
        drivers.start()
        self.addCleanup(drivers.stop)
        routes_assets._save_assets("demo", [{
            "id": "cast", "project_id": "demo", "type": "character", "name": "Ada",
            "primary_image": self.current, "character_sheet_path": self.sheet,
            "use_character_sheet_for_generation": True,
            "primary_image_versions": [
                {"version": 1, "image_url": self.old},
                {"version": 2, "image_url": self.current},
            ],
        }])
        routes_scenes._save_scenes("demo", [{
            "id": "scene", "name": "Scene",
            "reference_assets": [{"asset_id": "cast", "asset_type": "character", "asset_name": "Ada", "image_path": self.current}],
        }])
        routes_shots._save_shots("demo", [{
            "id": "shot", "project_id": "demo", "scene_id": "scene", "name": "Shot", "status": "draft",
            "assets": [{"asset_id": "cast", "role": "character", "asset_name": "Ada", "image_path": self.current}],
            "scene_asset_ids": ["cast"], "shot_asset_ids": [], "video_takes": [],
        }])
        app = FastAPI()
        app.include_router(routes_assets.router, prefix="/assets")
        app.include_router(routes_scenes.router, prefix="/scenes")
        app.include_router(routes_shots.router, prefix="/shots")
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fixture",
        ))

    async def pin(self, version):
        return (await self.http.put(self.pin_url, json={"version": version})).raise_for_status().json()

    async def frame(self):
        return await self.http.post("/shots/frame", json={
            "shot_id": "shot", "model_id": "qwen_image_edit", "prompt": "Ada looks toward the doorway.", "seed": 1,
        })

    async def video(self, refs=None):
        return await self.http.post("/shots/video", json={
            "project_id": "demo", "shot_id": "shot", "prompt": "Ada in the doorway.", "model_id": "test-r2v",
            "mode": "r2v", "reference_image_paths": refs or [], "skip_continuity": True,
        })

    async def test_lock_is_used_in_image_prompt_and_video_recipe(self):
        await self.pin(1)
        (await self.frame()).raise_for_status()
        frame_request = self.generate.await_args.args[0]
        self.assertEqual(frame_request.reference_image_paths, [self.old])
        self.assertIn("Picture 1 defines the character Ada", frame_request.prompt)
        (await self.video()).raise_for_status()
        self.assertEqual(self.generate.await_args.args[0].reference_image_paths, [self.old])
        video_recipe = self.video_jobs.await_args.args[1]["request"]["generation_request"]
        self.assertEqual(video_recipe["reference_image_paths"], [self.old])

        await self.pin(None)
        (await self.frame()).raise_for_status()
        self.assertEqual(self.generate.await_args.args[0].reference_image_paths, [self.sheet])

    async def test_pin_survives_scene_sync_and_a_stale_retention_edit(self):
        before = (await self.http.get(self.shot_url)).json()
        await self.pin(1)
        (await self.http.post("/scenes/demo/scene/sync-recipe")).raise_for_status()
        inherited = (await self.http.get(self.shot_url)).json()
        self.assertEqual(inherited["shot_asset_ids"], [])
        self.assertEqual(inherited["assets"][0]["primary_image_pin"]["version"], 1)
        before["assets"][0]["retention"] = "weak_reference"
        after = (await self.http.put(self.shot_url, json={"assets": before["assets"]})).raise_for_status().json()
        self.assertEqual(after["assets"][0]["primary_image_pin"]["image_url"], self.old)
        self.assertEqual(after["assets"][0]["retention"], "weak_reference")

    async def test_missing_and_over_capacity_pins_fail_before_submit(self):
        response = await self.http.put(self.pin_url, json={"version": 99})
        self.assertEqual(response.status_code, 404)
        await self.pin(1)
        self.info.max_reference_images = 1
        response = await self.video(["/synthetic/extra.png"])
        self.assertEqual(response.status_code, 400)
        self.assertIn("pinned asset images", response.json()["detail"])
        (self.vault / "demo" / "cast" / "one.png").unlink()
        response = await self.frame()
        self.assertEqual(response.status_code, 409)
        self.assertIn("Pinned primary image", response.json()["detail"])
        self.generate.assert_not_awaited()

    async def test_generation_save_does_not_undo_a_concurrent_pin(self):
        generate_result = self.generate.return_value

        async def pin_during_submit(request):
            await self.pin(1)
            return generate_result

        self.generate.side_effect = pin_during_submit
        (await self.frame()).raise_for_status()
        latest = (await self.http.get(self.shot_url)).json()
        self.assertEqual(latest["assets"][0]["primary_image_pin"]["version"], 1)
        self.assertEqual(latest["generation_recipe"]["reference_paths"], [self.sheet])
