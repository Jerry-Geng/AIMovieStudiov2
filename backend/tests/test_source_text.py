import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_source_text


class SourceTextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "demo"
        self.project.mkdir()
        app = FastAPI()
        app.include_router(routes_source_text.router, prefix="/source-text")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.patch = patch.object(routes_source_text, "VAULT_DIR", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_create_lists_and_reads_chapters_without_inlining_text(self):
        text = "序章\n\n第一章 雨夜\n林默走进车站。\n\n第二章 回声\n收音机响了。"
        response = self.client.post("/source-text/demo", json={"title": "试读原文", "text": text, "filename": "novel.txt"})
        self.assertEqual(response.status_code, 201, response.text)
        source = response.json()["source"]
        self.assertEqual(source["chapter_count"], 3)
        self.assertEqual([item["title"] for item in source["chapters"]], ["序章", "第一章 雨夜", "第二章 回声"])

        listed = self.client.get("/source-text/demo")
        self.assertEqual(listed.status_code, 200, listed.text)
        listed_source = listed.json()["sources"][0]
        self.assertNotIn("text", listed_source)

        chapter = self.client.get(f"/source-text/demo/{source['source_id']}/content", params={"chapter_id": "chapter-002"})
        self.assertEqual(chapter.status_code, 200, chapter.text)
        self.assertIn("第一章 雨夜", chapter.json()["text"])
        self.assertIn("林默走进车站", chapter.json()["text"])

    def test_duplicate_requires_explicit_opt_in(self):
        payload = {"title": "原文", "text": "第一章\n同一段文字"}
        first = self.client.post("/source-text/demo", json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        duplicate = self.client.post("/source-text/demo", json=payload)
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        self.assertEqual(duplicate.json()["detail"]["code"], "source_text_duplicate")
        copied = self.client.post("/source-text/demo", json={**payload, "allow_duplicate": True})
        self.assertEqual(copied.status_code, 201, copied.text)
        self.assertNotEqual(first.json()["source"]["source_id"], copied.json()["source"]["source_id"])

    def test_upload_rejects_media_and_accepts_text_file(self):
        bad = self.client.post("/source-text/demo/upload", files={"file": ("image.png", b"not media")})
        self.assertEqual(bad.status_code, 400, bad.text)
        good = self.client.post(
            "/source-text/demo/upload",
            data={"title": "上传原文"},
            files={"file": ("chapter.md", "# 第一章\n\n内容".encode("utf-8"), "text/markdown")},
        )
        self.assertEqual(good.status_code, 201, good.text)
        self.assertEqual(good.json()["source"]["format"], "md")

    def test_delete_uses_expected_update_guard(self):
        created = self.client.post("/source-text/demo", json={"text": "第一章\n内容"}).json()["source"]
        conflict = self.client.request(
            "DELETE",
            f"/source-text/demo/{created['source_id']}",
            json={"expected_updated_at": "stale"},
        )
        self.assertEqual(conflict.status_code, 409, conflict.text)
        deleted = self.client.delete(f"/source-text/demo/{created['source_id']}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.client.get("/source-text/demo").json()["sources"], [])


if __name__ == "__main__":
    unittest.main()
