import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_creation, routes_source_text
from core.creation_llm import CreationLLMError, CreationLLMReply


class CreationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "demo"
        self.project.mkdir()
        app = FastAPI()
        app.include_router(routes_source_text.router, prefix="/source-text")
        app.include_router(routes_creation.router, prefix="/creation")
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.addCleanup(lambda: self.client_context.__exit__(None, None, None))
        self.vault_patch = patch.object(routes_source_text, "VAULT_DIR", self.root)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def _source(self):
        response = self.client.post(
            "/source-text/demo",
            json={"title": "小说", "text": "第一章 雨夜\n林默走进车站。\n\n第二章 回声\n收音机响了。"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["source"]

    def test_session_keeps_source_reference_and_model_reply(self):
        source = self._source()
        created = self.client.post(
            "/creation/demo/sessions",
            json={"title": "第一章改编", "source_id": source["source_id"], "chapter_id": "chapter-001"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        session = created.json()["session"]

        fake_reply = CreationLLMReply(content="可以先从林默进入车站的动作切入。", provider="local", model="qwen3:8b", usage={"total_tokens": 12})
        with patch.object(routes_creation, "chat_completion", return_value=fake_reply) as mocked:
            response = self.client.post(
                f"/creation/demo/sessions/{session['session_id']}/messages",
                json={"content": "帮我讨论这一章的开场节奏。"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["message"]["content"], fake_reply.content)
        self.assertEqual(payload["context"]["chapter_id"], "chapter-001")
        self.assertEqual(len(payload["session"]["messages"]), 2)
        self.assertNotIn("林默走进车站", payload["session"]["messages"][0]["content"])
        model_messages = mocked.call_args.args[0]
        self.assertIn("林默走进车站", model_messages[0]["content"])

    def test_unavailable_model_does_not_fake_success_or_write_messages(self):
        created = self.client.post("/creation/demo/sessions", json={}).json()["session"]
        unavailable = CreationLLMError("creation_llm_unreachable", "模型服务不可达")
        with patch.object(routes_creation, "chat_completion", side_effect=unavailable):
            response = self.client.post(
                f"/creation/demo/sessions/{created['session_id']}/messages",
                json={"content": "开始创作"},
            )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["detail"]["code"], "creation_llm_unreachable")
        stored = self.client.get(f"/creation/demo/sessions/{created['session_id']}").json()["session"]
        self.assertEqual(stored["messages"], [])

    def test_public_config_never_contains_api_key(self):
        with patch.dict(os.environ, {
            "CREATION_LLM_PROVIDER": "local",
            "CREATION_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
            "CREATION_LLM_MODEL": "qwen3:8b",
            "CREATION_LLM_API_KEY": "secret-value",
        }, clear=False):
            response = self.client.get("/creation/demo/config")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("secret-value", response.text)
        self.assertTrue(response.json()["llm"]["configured"])


if __name__ == "__main__":
    unittest.main()
