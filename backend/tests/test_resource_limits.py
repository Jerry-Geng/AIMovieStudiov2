import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException

from api import routes_queues
from core.resource_limits import (
    RequestBudget,
    ResourceGuardMiddleware,
    ResourceLimits,
    build_resource_status,
    parse_size,
)


class ResourceLimitsTest(unittest.TestCase):
    def test_size_parser_and_environment_limits_are_bounded(self):
        self.assertEqual(parse_size("2GiB", 0), 2 * 1024**3)
        self.assertEqual(parse_size("10MB", 0), 10 * 1000**2)
        self.assertEqual(parse_size("off", 12), 0)
        with patch.dict(os.environ, {
            "AI_MOVIE_STUDIO_MAX_CONCURRENT_REQUESTS": "3",
            "AI_MOVIE_STUDIO_MAX_REQUEST_BYTES": "8MiB",
            "AI_MOVIE_STUDIO_MIN_FREE_BYTES": "512MiB",
            "AI_MOVIE_STUDIO_MAX_QUEUE_SCENES": "4",
            "AI_MOVIE_STUDIO_MAX_QUEUE_SHOTS": "12",
        }, clear=False):
            limits = ResourceLimits.from_env()
        self.assertEqual(limits.max_concurrent_requests, 3)
        self.assertEqual(limits.max_request_bytes, 8 * 1024**2)
        self.assertEqual(limits.min_free_bytes, 512 * 1024**2)
        self.assertEqual(limits.max_queue_scenes, 4)
        self.assertEqual(limits.max_queue_shots, 12)

    def test_request_budget_releases_without_going_negative(self):
        budget = RequestBudget()
        self.assertTrue(budget.try_acquire(1))
        self.assertFalse(budget.try_acquire(1))
        self.assertEqual(budget.active, 1)
        budget.release()
        budget.release()
        self.assertEqual(budget.active, 0)

    def test_status_reports_degraded_storage_without_reading_media(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "core.resource_limits.shutil.disk_usage",
                return_value=SimpleNamespace(total=100, used=95, free=5),
            ), patch.dict(os.environ, {
                "AI_MOVIE_STUDIO_MIN_FREE_BYTES": "10B",
            }, clear=False):
                status = build_resource_status(Path(directory))
        self.assertEqual(status["status"], "degraded")
        self.assertEqual(status["storage"]["free_bytes"], 5)
        self.assertEqual(status["storage"]["used_bytes"], 95)


class ResourceGuardMiddlewareTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.inner_called = False
        app = FastAPI()

        @app.post("/write")
        async def write():
            self.inner_called = True
            return {"ok": True}

        self.app = ResourceGuardMiddleware(app, storage_root=Path(self.temp.name))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test",
        ))

    async def test_oversized_request_is_rejected_before_route(self):
        with patch.dict(os.environ, {
            "AI_MOVIE_STUDIO_MAX_REQUEST_BYTES": "10B",
            "AI_MOVIE_STUDIO_MIN_FREE_BYTES": "0",
        }, clear=False):
            response = await self.http.post("/write", content=b"0123456789abcdef")
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["detail"]["code"], "request_too_large")
        self.assertFalse(self.inner_called)

    async def test_low_disk_is_rejected_before_route(self):
        with patch(
            "core.resource_limits.shutil.disk_usage",
            return_value=SimpleNamespace(total=100, used=95, free=5),
        ), patch.dict(os.environ, {
            "AI_MOVIE_STUDIO_MAX_REQUEST_BYTES": "1MiB",
            "AI_MOVIE_STUDIO_MIN_FREE_BYTES": "10B",
        }, clear=False):
            response = await self.http.post("/write", content=b"ok")
        self.assertEqual(response.status_code, 507)
        self.assertEqual(response.json()["detail"]["code"], "storage_pressure")
        self.assertFalse(self.inner_called)


class QueueResourceLimitTest(unittest.TestCase):
    def test_project_queue_uses_configured_scene_and_shot_limits(self):
        with patch.object(routes_queues, "_validate_identity"), patch.dict(os.environ, {
            "AI_MOVIE_STUDIO_MAX_QUEUE_SCENES": "1",
            "AI_MOVIE_STUDIO_MAX_QUEUE_SHOTS": "1",
        }, clear=False):
            with self.assertRaises(HTTPException) as scene_error:
                routes_queues._normalize_project_queue(
                    "demo", "frame", {
                        "modelId": "local",
                        "scenes": [
                            {"sceneId": "a", "shotIds": ["one"]},
                            {"sceneId": "b", "shotIds": ["two"]},
                        ],
                    },
                )
            self.assertEqual(scene_error.exception.detail, "Invalid project queue scene list")

            with self.assertRaises(HTTPException) as shot_error:
                routes_queues._normalize_project_queue(
                    "demo", "frame", {
                        "modelId": "local",
                        "scenes": [{"sceneId": "a", "shotIds": ["one", "two"]}],
                    },
                )
            self.assertEqual(shot_error.exception.detail, "Project queue exceeds the shot limit")
