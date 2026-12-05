import json
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import patch

from api import routes_comments


class ProjectCommentsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.vault = self.root / "assets"
        self.project = self.vault / "film"
        self.project.mkdir(parents=True)
        (self.project / "scenes.json").write_text(json.dumps([
            {"id": "scene-1", "name": "Kitchen", "updated_at": "v1"},
        ]), encoding="utf-8")
        (self.project / "assets.json").write_text(json.dumps([
            {"id": "asset-1", "name": "Ada", "type": "character", "version": 2},
        ]), encoding="utf-8")
        (self.project / "shots.json").write_text(json.dumps([
            {
                "id": "shot-1", "name": "Ada enters", "scene_id": "scene-1", "source_version": 3,
                "video_takes": [{"id": "take-1", "created_at": "take-v1", "model_id": "test"}],
            },
        ]), encoding="utf-8")
        (self.project / "timeline.json").write_text(json.dumps({
            "videoTracks": [{"id": "video-1", "clips": [{"id": "clip-1", "startTime": 0, "sourceId": "shot-1"}]}],
            "audioTracks": [],
        }), encoding="utf-8")
        self.vault_patch = patch.object(routes_comments, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)
        app = FastAPI()
        app.include_router(routes_comments.router, prefix="/comments")
        self.client = TestClient(app)

    def test_comments_cover_targets_replies_references_and_stale_versions(self):
        created = self.client.post("/comments/film", json={
            "target_type": "shot",
            "target_id": "shot-1",
            "body": "请保持入画动作连续",
            "assignee_id": "editor-1",
            "references": [
                {"target_type": "asset", "target_id": "asset-1", "label": "角色 Ada"},
                {"target_type": "timeline_clip", "target_id": "clip-1"},
            ],
        })
        self.assertEqual(created.status_code, 201, created.text)
        comment = created.json()
        self.assertEqual(comment["target"]["version"], "3")
        self.assertEqual(comment["target_state"]["state"], "current")
        self.assertEqual(len(comment["references"]), 2)

        reply = self.client.post("/comments/film", json={
            "target_type": "shot", "target_id": "shot-1", "parent_id": comment["id"],
            "body": "已在下一版分镜中保留动作锚点",
        })
        self.assertEqual(reply.status_code, 201, reply.text)
        self.assertEqual(reply.json()["thread_id"], comment["thread_id"])

        listed = self.client.get("/comments/film", params={"target_type": "shot", "target_id": "shot-1"})
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["comments"]), 2)
        self.assertEqual(listed.json()["comments"][0]["reply_count"], 1)

        update = self.client.put(f"/comments/film/{comment['id']}", json={
            "body": "请保持入画动作与上一镜连续",
            "expected_revision": 1,
        })
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(update.json()["revision"], 2)
        conflict = self.client.put(f"/comments/film/{comment['id']}", json={
            "body": "过期修改", "expected_revision": 1,
        })
        self.assertEqual(conflict.status_code, 409, conflict.text)

        resolved = self.client.post(f"/comments/film/{comment['id']}/resolve")
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertEqual(resolved.json()["status"], "resolved")
        self.assertIsNotNone(resolved.json()["resolved_at"])
        reopened = self.client.post(f"/comments/film/{comment['id']}/reopen")
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.assertEqual(reopened.json()["status"], "reopened")
        self.assertIsNone(reopened.json()["resolved_at"])

        shots = json.loads((self.project / "shots.json").read_text(encoding="utf-8"))
        shots[0]["source_version"] = 4
        (self.project / "shots.json").write_text(json.dumps(shots), encoding="utf-8")
        stale = self.client.get("/comments/film", params={"target_id": "shot-1"})
        self.assertEqual(stale.status_code, 200, stale.text)
        self.assertEqual(stale.json()["comments"][0]["target_state"]["state"], "stale")

    def test_invalid_targets_and_cross_target_replies_are_rejected(self):
        missing = self.client.post("/comments/film", json={
            "target_type": "shot", "target_id": "missing", "body": "不应创建",
        })
        self.assertEqual(missing.status_code, 404, missing.text)
        first = self.client.post("/comments/film", json={
            "target_type": "scene", "target_id": "scene-1", "body": "场景评论",
        }).json()
        cross_target = self.client.post("/comments/film", json={
            "target_type": "shot", "target_id": "shot-1", "parent_id": first["id"], "body": "错误线程",
        })
        self.assertEqual(cross_target.status_code, 409, cross_target.text)
        bad_reference = self.client.post("/comments/film", json={
            "target_type": "shot", "target_id": "shot-1", "body": "错误引用",
            "references": [{"target_type": "asset", "target_id": "missing"}],
        })
        self.assertEqual(bad_reference.status_code, 404, bad_reference.text)

    def test_summary_and_unresolved_filter(self):
        created = self.client.post("/comments/film", json={
            "target_type": "timeline_clip", "target_id": "clip-1", "body": "检查音画切点",
        }).json()
        self.client.post(f"/comments/film/{created['id']}/resolve")
        summary = self.client.get("/comments/film/summary")
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertEqual(summary.json()["total"], 1)
        self.assertEqual(summary.json()["by_status"]["resolved"], 1)
        unresolved = self.client.get("/comments/film", params={"include_resolved": "false"})
        self.assertEqual(unresolved.status_code, 200, unresolved.text)
        self.assertEqual(unresolved.json()["comments"], [])


if __name__ == "__main__":
    unittest.main()
