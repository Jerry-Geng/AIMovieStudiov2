import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_creation, routes_scenes, routes_shots, routes_source_text
from core.creation_llm import CreationLLMConfig, CreationLLMError, CreationLLMReply, chat_completion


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
        self.scene_vault_patch = patch.object(routes_scenes, "VAULT_DIR", self.root)
        self.scene_vault_patch.start()
        self.addCleanup(self.scene_vault_patch.stop)
        self.shot_vault_patch = patch.object(routes_shots, "VAULT_DIR", self.root)
        self.shot_vault_patch.start()
        self.addCleanup(self.shot_vault_patch.stop)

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

    def test_dify_adapter_persists_provider_conversation_id_only_after_first_reply(self):
        config = CreationLLMConfig(
            provider="dify",
            base_url="http://dify.local",
            model="creation-chatflow",
            api_key="app-secret",
            timeout_seconds=10,
            temperature=0.7,
            max_tokens=512,
            dify_input_context_key="context",
        )
        with patch("core.creation_llm._request_json", return_value={"answer": "第一轮", "conversation_id": "dify-conversation-1", "metadata": {}}) as request:
            first = chat_completion(
                [{"role": "system", "content": "系统"}, {"role": "user", "content": "你好"}],
                session_id="session-local",
                config=config,
            )
        self.assertEqual(first.conversation_id, "dify-conversation-1")
        self.assertNotIn("conversation_id", request.call_args.args[1])
        with patch("core.creation_llm._request_json", return_value={"answer": "第二轮", "conversation_id": "dify-conversation-1", "metadata": {}}) as request:
            chat_completion(
                [{"role": "system", "content": "系统"}, {"role": "assistant", "content": "第一轮"}, {"role": "user", "content": "继续"}],
                session_id="session-local",
                provider_conversation_id=first.conversation_id,
                config=config,
            )
        self.assertEqual(request.call_args.args[1]["conversation_id"], "dify-conversation-1")

    def test_screenplay_draft_is_saved_as_pending_with_source_scope(self):
        source = self._source()
        created = self.client.post(
            "/creation/demo/sessions",
            json={"title": "改编", "source_id": source["source_id"], "chapter_id": "chapter-001"},
        ).json()["session"]
        model_payload = {
            "title": "雨夜开场",
            "logline": "林默在雨夜进入车站。",
            "scenes": [{
                "heading": "INT. 车站 - NIGHT",
                "location": "车站",
                "time_of_day": "NIGHT",
                "action": "林默走进空旷的车站。",
                "source_quote": "林默走进车站。",
                "characters": ["林默"],
                "shots": [{
                    "shot_type": "medium",
                    "description": "中景，林默推门进入。",
                    "action": "林默走进车站。",
                    "dialogue": [],
                    "transition": "",
                    "source_quote": "林默走进车站。",
                }],
            }],
        }
        fake_reply = CreationLLMReply(content=json.dumps(model_payload, ensure_ascii=False), provider="local", model="qwen3:8b", usage={})
        with patch.object(routes_creation, "chat_completion", return_value=fake_reply):
            response = self.client.post(
                f"/creation/demo/sessions/{created['session_id']}/screenplay-drafts",
                json={"scene_count": 1, "shots_per_scene": 1},
            )
        self.assertEqual(response.status_code, 201, response.text)
        draft = response.json()["draft"]
        self.assertEqual(draft["status"], "pending")
        self.assertEqual(draft["source_id"], source["source_id"])
        self.assertEqual(draft["content"]["scenes"][0]["shots"][0]["shot_type"], "medium")
        listed = self.client.get("/creation/demo/drafts", params={"session_id": created["session_id"]})
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["drafts"][0]["draft_id"], draft["draft_id"])

        changed_payload = {
            "title": "雨夜开场重写",
            "scenes": [{
                "heading": "EXT. 车站广场 - NIGHT",
                "action": "林默在雨幕中停下脚步。",
                "source_quote": "林默走进车站。",
                "shots": [{"shot_type": "wide", "description": "远景，雨幕中的车站。", "action": "林默停下脚步。", "dialogue": []}],
            }],
        }
        with patch.object(routes_creation, "chat_completion", return_value=CreationLLMReply(content=json.dumps(changed_payload, ensure_ascii=False), provider="local", model="qwen3:8b", usage={})):
            regenerated = self.client.post(
                f"/creation/demo/drafts/{draft['draft_id']}/scenes/1/regenerate",
                json={"shots_per_scene": 1},
            )
        self.assertEqual(regenerated.status_code, 200, regenerated.text)
        self.assertEqual(regenerated.json()["draft"]["revision"], 2)
        self.assertEqual(regenerated.json()["draft"]["content"]["scenes"][0]["heading"], "EXT. 车站广场 - NIGHT")
        diff = self.client.get(f"/creation/demo/drafts/{draft['draft_id']}/diff", params={"from_revision": 1, "to_revision": 2})
        self.assertEqual(diff.status_code, 200, diff.text)
        self.assertTrue(diff.json()["changes"])

    def test_invalid_screenplay_draft_is_not_saved(self):
        created = self.client.post("/creation/demo/sessions", json={}).json()["session"]
        source = self._source()
        with patch.object(routes_creation, "chat_completion", return_value=CreationLLMReply(content="not json", provider="local", model="qwen3:8b", usage={})):
            response = self.client.post(
                f"/creation/demo/sessions/{created['session_id']}/screenplay-drafts",
                json={"source_id": source["source_id"]},
            )
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["detail"]["code"], "creation_draft_invalid")
        self.assertEqual(self.client.get("/creation/demo/drafts").json()["drafts"], [])

    def test_approval_apply_is_idempotent_and_undo_is_scoped(self):
        source = self._source()
        session = self.client.post(
            "/creation/demo/sessions",
            json={"title": "应用测试", "source_id": source["source_id"], "chapter_id": "chapter-001"},
        ).json()["session"]
        payload = {
            "title": "应用测试剧本",
            "scenes": [{
                "heading": "INT. 车站 - NIGHT",
                "location": "车站",
                "time_of_day": "night",
                "action": "林默进入车站。",
                "shots": [{"shot_type": "medium", "description": "林默进入车站。", "action": "林默进入车站。", "dialogue": []}],
            }],
        }
        with patch.object(routes_creation, "chat_completion", return_value=CreationLLMReply(content=json.dumps(payload, ensure_ascii=False), provider="local", model="qwen3:8b", usage={})):
            draft = self.client.post(
                f"/creation/demo/sessions/{session['session_id']}/screenplay-drafts",
                json={"scene_count": 1, "shots_per_scene": 1},
            ).json()["draft"]

        blocked = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/apply", json={"scene_numbers": [1]})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        approved = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/approve", json={"expected_revision": 1})
        self.assertEqual(approved.status_code, 200, approved.text)
        applied = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/apply", json={"scene_numbers": [1], "expected_revision": 1})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(len(applied.json()["applied"]), 1)
        application_id = applied.json()["applied"][0]["application_id"]
        repeated = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/apply", json={"scene_numbers": [1]})
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertTrue(repeated.json()["idempotent"])
        self.assertEqual(len(repeated.json()["skipped"]), 1)
        self.assertEqual(len(routes_scenes._load_scenes("demo")), 1)
        undone = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/applications/{application_id}/undo")
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(undone.json()["application"]["status"], "undone")
        self.assertEqual(routes_scenes._load_scenes("demo"), [])
        repeated_undo = self.client.post(f"/creation/demo/drafts/{draft['draft_id']}/applications/{application_id}/undo")
        self.assertEqual(repeated_undo.status_code, 200, repeated_undo.text)
        self.assertTrue(repeated_undo.json()["idempotent"])


if __name__ == "__main__":
    unittest.main()
