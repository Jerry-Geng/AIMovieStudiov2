import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from api import routes_queues as queues


def failure(shot_id, error=None):
    return {"shotId": shot_id, "name": shot_id, "error": error or f"Original failure for {shot_id}"}


def failed_scene(scene_id, failed_ids, completed_ids=()):
    return {
        "sceneId": scene_id,
        "status": "failed",
        "shotIds": [*completed_ids, *failed_ids],
        "completedShotIds": list(completed_ids),
        "failedShots": [failure(shot_id) for shot_id in failed_ids],
    }


class ProjectQueueRetryTest(unittest.IsolatedAsyncioTestCase):
    url = "/projects/demo/batch/video"

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.release = asyncio.Event()
        self.submitted = []
        self.fail_next = False
        self.fail_models = set()
        self.approved_draft = {
            "id": "approved", "resolution": "fast", "approved_for_final": True, "model_id": "local-video",
        }

        async def get_shot(project, scene, shot_id):
            return {
                "id": shot_id, "name": shot_id, "frame_image_path": "/synthetic/anchor.png",
                "video_takes": [self.approved_draft],
            }

        async def submit(kind, state, shot):
            model_id = state.get("activeModelId", state["modelId"])
            self.submitted.append((
                kind, state["sceneId"], shot["id"], model_id,
                state["resolution"], state["durationSeconds"], shot["video_takes"][0]["id"],
            ))
            if model_id in self.fail_models:
                self.fail_models.remove(model_id)
                raise RuntimeError(f"{model_id} unavailable")
            if self.fail_next:
                self.fail_next = False
                raise RuntimeError("simulated submission failure")
            return {"status": "pending", "job_id": "test-job", "take_id": "test-take"}

        async def poll(kind, state):
            return {"status": "completed" if self.release.is_set() else "processing"}

        async def verify(kind_state, shot_id):
            return None

        overrides = patch.multiple(
            queues,
            STATE_DIR=Path(temp.name),
            _queue_locks={},
            _project_queue_locks={},
            _queue_workers={},
            _project_queue_workers={},
            _scheduler_lock=asyncio.Lock(),
            _QUEUE_POLL_SECONDS=0.005,
            _validate_identity=lambda *args: None,
            _validate_video_resolution=lambda model_id, resolution: resolution,
            _get_queue_shot=get_shot,
            _submit_queue_shot=submit,
            _poll_queue_job=poll,
            _verify_completed_video=verify,
        )
        overrides.start()
        self.addCleanup(overrides.stop)
        self.addAsyncCleanup(queues.shutdown_scene_queue_workers)
        app = FastAPI()
        app.include_router(queues.router)
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ))

        self.batch = {
            "version": 1, "projectId": "demo", "kind": "video", "batchId": "original",
            "modelId": "local-video", "durationSeconds": 9, "resolution": "native",
            "status": "failed", "currentSceneId": None, "runner": "server",
            "scenes": [failed_scene("a", ["one", "two"], ["done"]), failed_scene("b", ["three"])],
        }
        await queues._save_project_queue("demo", "video", self.batch)
        for scene in self.batch["scenes"]:
            await queues._checkpoint(queues._queue_path("demo", scene["sceneId"], "video"), {
                **scene, "batchId": "original",
            }, preserve_control=False)

    async def wait_snapshot(self, predicate):
        async with asyncio.timeout(2):
            while True:
                snapshot = (await self.http.get(self.url)).raise_for_status().json()
                if predicate(snapshot):
                    return snapshot
                await asyncio.sleep(0.005)

    async def test_single_retry_preserves_other_failures_then_bulk_retry_runs_them(self):
        accepted = await self.http.post(self.url + "/retry", json={"sceneId": "a", "shotId": "one"})
        self.assertEqual(accepted.status_code, 200)
        active = await self.wait_snapshot(
            lambda state: self.submitted and (state["currentQueue"] or {}).get("activeShotId") == "one",
        )
        self.assertEqual(active["currentQueue"]["shotIds"], ["one"])
        self.assertEqual(active["state"]["scenes"][0]["retryShotIds"], ["one"])
        self.assertEqual(self.submitted, [("video", "a", "one", "local-video", "native", 9, "approved")])
        second = await self.http.post(self.url + "/retry", json={"sceneId": "a", "shotId": "one"})
        self.assertEqual(second.status_code, 409)

        async with asyncio.timeout(2):
            path = queues._queue_path("demo", "a", "video")
            while (await queues._load_checkpoint(path)).get("activeJobId") != "test-job":
                await asyncio.sleep(0.005)
        await queues.shutdown_scene_queue_workers()
        await queues.resume_saved_scene_queues()
        self.release.set()
        terminal = await self.wait_snapshot(lambda state: state["state"]["status"] == "failed")
        a, b = terminal["state"]["scenes"]
        self.assertEqual(a["completedShotIds"], ["done", "one"])
        self.assertEqual(a["failedShots"], [failure("two")])
        self.assertEqual(b["failedShots"], [failure("three")])
        self.assertEqual(len(self.submitted), 1)
        self.assertNotIn("retryShotIds", a)
        self.assertEqual((await self.http.get(self.url)).json(), terminal)
        self.assertTrue(self.approved_draft["approved_for_final"])

        (await self.http.post(self.url + "/retry")).raise_for_status()
        final = await self.wait_snapshot(lambda state: state["state"]["status"] == "completed")
        self.assertEqual([submitted[2] for submitted in self.submitted], ["one", "two", "three"])
        self.assertEqual(final["state"]["failedSceneIds"], [])

    async def test_failed_retry_keeps_new_error_and_unattempted_errors(self):
        self.fail_next = True
        response = await self.http.post(self.url + "/retry", json={"sceneId": "a", "shotId": "one"})
        response.raise_for_status()
        terminal = await self.wait_snapshot(lambda snapshot: snapshot["state"]["status"] == "failed")
        self.assertCountEqual(terminal["state"]["scenes"][0]["failedShots"], [
            failure("one", "simulated submission failure"), failure("two"),
        ])
        self.assertEqual(len(self.submitted), 1)

    async def test_rejects_unfailed_or_wrong_scene_and_other_active_kind(self):
        for scene_id, shot_id in [("a", "done"), ("b", "one"), ("unknown", "one")]:
            result = await self.http.post(self.url + "/retry", json={"sceneId": scene_id, "shotId": shot_id})
            self.assertEqual(result.status_code, 409)
        malformed = await self.http.post(self.url + "/retry", json={"sceneId": "a"})
        self.assertEqual(malformed.status_code, 422)
        await queues._save_project_queue("demo", "frame", {**self.batch, "kind": "frame", "status": "paused"})
        blocked = await self.http.post(self.url + "/retry", json={"sceneId": "a", "shotId": "one"})
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(self.submitted, [])

    async def test_fallback_model_retries_same_input_and_records_batch_summary(self):
        self.release.set()
        self.fail_models.add("local-video")
        response = await self.http.post(self.url + "/start", json={
            "modelId": "local-video",
            "fallbackModelIds": ["fallback-video"],
            "retryPolicy": {"maxAttempts": 2, "backoffSeconds": 0, "maxBackoffSeconds": 0},
            "rateLimitSeconds": 0,
            "durationSeconds": 9,
            "resolution": "native",
            "scenes": [{"sceneId": "a", "shotIds": ["one"]}],
        })
        response.raise_for_status()
        terminal = await self.wait_snapshot(lambda snapshot: snapshot["state"]["status"] == "completed")
        self.assertEqual([submitted[3] for submitted in self.submitted], ["local-video", "fallback-video"])
        scene = terminal["state"]["scenes"][0]
        self.assertEqual(scene["completedShotIds"], ["one"])
        self.assertEqual([attempt["modelId"] for attempt in scene["attempts"]["one"]], ["local-video", "fallback-video"])
        self.assertEqual(scene["attempts"]["one"][0]["status"], "failed")
        self.assertEqual(scene["attempts"]["one"][1]["status"], "completed")
        self.assertEqual(terminal["state"]["failureSummary"]["fallbackShots"], 1)
        self.assertEqual(terminal["state"]["failureSummary"]["retriedShots"], 1)
        self.assertEqual(terminal["state"]["failureSummary"]["failed"], 0)
        self.assertEqual(terminal["state"]["failureSummary"]["byModel"], {"local-video": 1, "fallback-video": 1})
