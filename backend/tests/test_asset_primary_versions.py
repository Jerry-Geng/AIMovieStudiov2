import asyncio
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from PIL import Image

from api import routes_assets as assets


def image_bytes(rgb, format="PNG"):
    output = BytesIO()
    Image.new("RGB", (2, 2), rgb).save(output, format=format)
    return output.getvalue()


class AssetPrimaryVersionTest(unittest.IsolatedAsyncioTestCase):
    base = "/assets/demo/card"
    old_url = "/assets/demo/card/primary.png"

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.folder = self.vault / "demo" / "card"
        self.folder.mkdir(parents=True)
        self.old_image = image_bytes((255, 0, 0))
        (self.folder / "primary.png").write_bytes(self.old_image)
        overrides = patch.multiple(assets, VAULT_DIR=self.vault, _auto_analyze_asset=AsyncMock())
        overrides.start()
        self.addCleanup(overrides.stop)
        assets._save_assets("demo", [{
            "id": "card", "project_id": "demo", "type": "character", "name": "Synthetic card",
            "version": 1, "status": "ready", "primary_image": self.old_url, "thumbnail": self.old_url,
            "description": "Keep this description", "generation_prompt": "Original prompt",
            "created_at": "2026-01-01T00:00:00", "updated_at": "2026-01-01T00:00:00",
        }])
        app = FastAPI()
        app.include_router(assets.router, prefix="/assets")
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fixture",
        ))

    async def upload(self, data, filename="uploaded.png"):
        return await self.http.post(self.base + "/primary-image/versions", files={
            "file": (filename, data, "image/png"),
        })

    def image_at(self, url):
        return (self.vault / url.removeprefix("/assets/")).read_bytes()

    async def test_legacy_url_stays_unchanged_and_restore_keeps_new_version(self):
        initial = (await self.http.get(self.base)).raise_for_status().json()
        self.assertEqual(initial["active_primary_version"], 1)
        self.assertEqual(initial["primary_image_versions"][0]["image_url"], self.old_url)
        replacement = image_bytes((0, 230, 20))
        updated = (await self.upload(replacement)).raise_for_status().json()
        self.assertEqual(updated["active_primary_version"], 2)
        self.assertNotEqual(updated["primary_image"], self.old_url)
        self.assertEqual(self.image_at(self.old_url), self.old_image)
        self.assertEqual(self.image_at(updated["primary_image"]), replacement)
        self.assertEqual(updated["description"], "Keep this description")

        restored = (await self.http.post(self.base + "/primary-image/versions/1/activate")).raise_for_status().json()
        self.assertEqual(restored["active_primary_version"], 1)
        self.assertEqual(restored["primary_image"], self.old_url)
        self.assertEqual(restored["generation_prompt"], "Original prompt")
        self.assertEqual(len(restored["primary_image_versions"]), 2)
        self.assertEqual(self.image_at(updated["primary_image"]), replacement)
        self.assertEqual(assets._auto_analyze_asset.await_count, 0)

    async def test_generated_replacement_gets_a_new_file_and_its_own_prompt(self):
        fixture = image_bytes((30, 70, 150), format="JPEG")
        (self.vault / "demo" / "generated.jpg").write_bytes(fixture)
        saved = (await self.http.post("/assets/save-generated", json={
            "project_id": "demo", "asset_id": "card", "name": "Synthetic card",
            "image_url": "/assets/demo/generated.jpg", "prompt": "New prompt",
        })).raise_for_status().json()
        self.assertEqual(saved["active_primary_version"], 2)
        self.assertTrue(saved["primary_image"].endswith(".jpg"))
        self.assertEqual(self.image_at(saved["primary_image"]), fixture)
        self.assertEqual(self.image_at(self.old_url), self.old_image)
        self.assertEqual(saved["primary_image_versions"][-1]["generation_prompt"], "New prompt")

    async def test_concurrent_uploads_both_survive_and_invalid_updates_do_not_publish(self):
        left = image_bytes((10, 80, 0))
        right = image_bytes((0, 90, 90))
        first, second = await asyncio.gather(self.upload(left), self.upload(right))
        for result in (first, second):
            result.raise_for_status()
        current = (await self.http.get(self.base)).raise_for_status().json()
        self.assertEqual([version["version"] for version in current["primary_image_versions"]], [1, 2, 3])
        self.assertCountEqual([
            self.image_at(version["image_url"]) for version in current["primary_image_versions"]
        ], [self.old_image, left, right])
        self.assertEqual((await self.upload(b"not an image")).status_code, 422)
        self.assertEqual((await self.http.put(self.base, json={"primary_image": self.old_url})).status_code, 422)
        self.assertEqual((await self.http.post(self.base + "/primary-image/versions/9/activate")).status_code, 404)
        self.assertEqual((await self.http.get(self.base)).json(), current)

    async def test_failed_index_write_keeps_the_previous_image_and_history(self):
        with patch.object(assets, "_save_assets", side_effect=OSError("simulated storage error")):
            with self.assertRaises(OSError):
                await self.upload(image_bytes((0, 0, 255)))
        current = (await self.http.get(self.base)).raise_for_status().json()
        self.assertEqual(current["primary_image"], self.old_url)
        self.assertEqual(len(current["primary_image_versions"]), 1)
        self.assertEqual([path.name for path in self.folder.iterdir()], ["primary.png"])
