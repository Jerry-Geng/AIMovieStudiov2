import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_director


class DirectorSessionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.project_dir = self.vault / "demo"
        self.project_dir.mkdir()
        self.vault_patch = patch.object(routes_director, "VAULT_DIR", self.vault)
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.env_patch = patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        routes_director._SESSION_LOCKS.clear()
        self.addCleanup(routes_director._SESSION_LOCKS.clear)

        app = FastAPI()
        app.include_router(routes_director.router, prefix="/director")
        self.client = TestClient(app)

    def test_session_persists_context_and_messages_as_structured_cards(self):
        created = self.client.post("/director/demo/sessions", json={
            "title": "第一幕导演台",
            "context": {"scope": "scene", "focus": "雨夜车站", "scene_ids": ["scene-1"]},
        })
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["id"]

        updated = self.client.patch(f"/director/demo/sessions/{session_id}", json={
            "context": {"scope": "shot", "focus": "角色从车站入口走向月台", "shot_ids": ["shot-1"]},
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["context"]["scope"], "shot")

        response = self.client.post(f"/director/demo/sessions/{session_id}/messages", json={
            "content": "把这一段拆成三个有节奏的镜头",
        })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["messages"]), 2)
        self.assertEqual(payload["messages"][0]["role"], "user")
        self.assertEqual(payload["messages"][1]["role"], "assistant")
        self.assertEqual(len(payload["cards"]), 1)
        self.assertEqual(payload["cards"][0]["status"], "proposed")
        self.assertFalse(payload["cards"][0]["payload"]["safe_to_apply"])
        self.assertFalse((self.project_dir / "scenes.json").exists())
        self.assertFalse((self.project_dir / "shots.json").exists())

        persisted = self.client.get(f"/director/demo/sessions/{session_id}")
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual(persisted.json()["context"]["shot_ids"], ["shot-1"])
        self.assertEqual(len(persisted.json()["messages"]), 2)

    def test_card_decision_only_changes_session_and_is_not_project_apply(self):
        created = self.client.post("/director/demo/sessions", json={}).json()
        session_id = created["id"]
        generated = self.client.post(f"/director/demo/sessions/{session_id}/messages", json={"content": "设计一个角色卡"})
        card_id = generated.json()["cards"][0]["id"]

        accepted = self.client.post(
            f"/director/demo/sessions/{session_id}/cards/{card_id}/decision",
            json={"status": "accepted"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["cards"][0]["status"], "accepted")
        self.assertFalse((self.project_dir / "assets.json").exists())

        repeated = self.client.post(
            f"/director/demo/sessions/{session_id}/cards/{card_id}/decision",
            json={"status": "rejected"},
        )
        self.assertEqual(repeated.status_code, 409)

    def test_creative_plan_has_independent_blocks_with_rewrite_and_rollback(self):
        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        created = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans",
            json={"idea": "一名修复旧收音机的人，在停电的城市里收到未来的求救信号"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        payload = created.json()
        self.assertEqual(len(payload["creative_plans"]), 1)
        plan = payload["creative_plans"][0]
        self.assertEqual({block["kind"] for block in plan["blocks"]}, {
            "theme", "characters", "world", "scene_outline", "screenplay",
        })
        self.assertTrue(all(block["status"] == "proposed" for block in plan["blocks"]))
        self.assertTrue(all(len(block["revisions"]) == 1 for block in plan["blocks"]))

        theme = next(block for block in plan["blocks"] if block["kind"] == "theme")
        original_revision_id = theme["current_revision_id"]
        accepted = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{plan['id']}/blocks/{theme['id']}/decision",
            json={"status": "accepted"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        accepted_theme = next(block for block in accepted.json()["creative_plans"][0]["blocks"] if block["id"] == theme["id"])
        self.assertEqual(accepted_theme["status"], "accepted")

        rewritten = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{plan['id']}/blocks/{theme['id']}/rewrite",
            json={"instruction": "把主题改得更偏向人与技术之间的信任"},
        )
        self.assertEqual(rewritten.status_code, 200, rewritten.text)
        rewritten_theme = next(block for block in rewritten.json()["creative_plans"][0]["blocks"] if block["id"] == theme["id"])
        self.assertEqual(rewritten_theme["status"], "proposed")
        self.assertEqual(len(rewritten_theme["revisions"]), 2)
        self.assertNotEqual(rewritten_theme["current_revision_id"], original_revision_id)

        rolled_back = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{plan['id']}/blocks/{theme['id']}/rollback",
            json={},
        )
        self.assertEqual(rolled_back.status_code, 200, rolled_back.text)
        rolled_back_theme = next(block for block in rolled_back.json()["creative_plans"][0]["blocks"] if block["id"] == theme["id"])
        self.assertEqual(rolled_back_theme["current_revision_id"], original_revision_id)
        self.assertEqual(rolled_back_theme["content"], theme["content"])
        self.assertEqual(rolled_back_theme["status"], "proposed")

        rejected = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{plan['id']}/blocks/{theme['id']}/decision",
            json={"status": "rejected"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        rejected_theme = next(block for block in rejected.json()["creative_plans"][0]["blocks"] if block["id"] == theme["id"])
        self.assertEqual(rejected_theme["status"], "rejected")
        self.assertFalse((self.project_dir / "assets.json").exists())
        self.assertFalse((self.project_dir / "scenes.json").exists())
        self.assertFalse((self.project_dir / "screenplay.json").exists())

    def test_unknown_project_and_session_are_rejected(self):
        self.assertEqual(self.client.get("/director/missing/sessions").status_code, 404)
        self.assertEqual(self.client.get("/director/demo/sessions/missing").status_code, 404)

    def test_screenplay_plan_can_preview_edit_and_apply_only_after_confirmation(self):
        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        creative = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans",
            json={"idea": "一名修复旧收音机的人收到未来的求救信号"},
        ).json()
        creative_plan_id = creative["creative_plans"][0]["id"]

        generated = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{creative_plan_id}/screenplay-plans",
        )
        self.assertEqual(generated.status_code, 201, generated.text)
        screenplay_plan = generated.json()["screenplay_plans"][0]
        self.assertEqual(screenplay_plan["status"], "draft")
        self.assertEqual(len(screenplay_plan["scenes"]), 1)
        self.assertGreaterEqual(len(screenplay_plan["scenes"][0]["shots"]), 1)
        self.assertFalse((self.project_dir / "scenes.json").exists())
        self.assertFalse((self.project_dir / "shots.json").exists())

        editable_scenes = generated.json()["screenplay_plans"][0]["scenes"]
        editable_scenes[0]["name"] = "未来信号·修订场"
        editable_scenes[0]["shots"][0]["name"] = "收音机特写"
        editable_scenes[0]["shots"][0]["description"] = "镜头贴近旋钮，指针在静电中停住。"
        edited = self.client.put(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}",
            json={"scenes": editable_scenes},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        edited_plan = edited.json()["screenplay_plans"][0]
        self.assertEqual(edited_plan["scenes"][0]["name"], "未来信号·修订场")
        self.assertEqual(edited_plan["scenes"][0]["shots"][0]["name"], "收音机特写")

        rejected_without_confirmation = self.client.post(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}/apply",
            json={"confirm": False},
        )
        self.assertEqual(rejected_without_confirmation.status_code, 400)
        self.assertFalse((self.project_dir / "scenes.json").exists())

        (self.project_dir / "scenes.json").write_text(json.dumps([{"id": "existing-scene"}], ensure_ascii=False), encoding="utf-8")
        applied = self.client.post(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}/apply",
            json={"confirm": True},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        result = applied.json()
        self.assertEqual(result["scenes_created"], 1)
        self.assertEqual(result["shots_created"], 1)
        self.assertEqual(result["session"]["screenplay_plans"][0]["status"], "applied")
        scenes = json.loads((self.project_dir / "scenes.json").read_text(encoding="utf-8"))
        shots = json.loads((self.project_dir / "shots.json").read_text(encoding="utf-8"))
        self.assertEqual(scenes[0]["id"], "existing-scene")
        self.assertEqual(scenes[1]["name"], "未来信号·修订场")
        self.assertEqual(scenes[1]["shot_ids"], [shots[0]["id"]])
        self.assertEqual(shots[0]["name"], "收音机特写")
        self.assertEqual(shots[0]["scene_id"], scenes[1]["id"])
        self.assertEqual(shots[0]["script_breakdown_index"], 0)

        repeated = self.client.post(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}/apply",
            json={"confirm": True},
        )
        self.assertEqual(repeated.status_code, 409)
        edited_after_apply = self.client.put(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}",
            json={"scenes": editable_scenes},
        )
        self.assertEqual(edited_after_apply.status_code, 409)

    def test_asset_plan_exposes_exact_candidates_new_drafts_and_conflicts_without_mutation(self):
        assets = [
            {"id": "character-ada-1", "type": "character", "name": "Ada", "primary_image": "/assets/demo/ada-1.png"},
            {"id": "character-ada-2", "type": "character", "name": "Ada", "primary_image": "/assets/demo/ada-2.png"},
            {"id": "location-station", "type": "location", "name": "车站大厅", "primary_image": "/assets/demo/station.png"},
            {"id": "prop-radio", "type": "prop", "name": "旧收音机", "primary_image": None},
        ]
        assets_path = self.project_dir / "assets.json"
        assets_path.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
        original_assets = assets_path.read_text(encoding="utf-8")

        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        creative = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans",
            json={"idea": "收音机收到来自未来的求救信号"},
        ).json()
        creative_plan = creative["creative_plans"][0]
        session_file = self.project_dir / "director_sessions.json"
        session_data = json.loads(session_file.read_text(encoding="utf-8"))
        blocks = next(item for item in session_data[0]["creative_plans"] if item["id"] == creative_plan["id"])["blocks"]
        next(block for block in blocks if block["kind"] == "characters")["content"] = [{"name": "Ada", "wardrobe": "红色外套"}]
        next(block for block in blocks if block["kind"] == "world")["content"] = {
            "setting": "车站大厅",
            "visual_style": "胶片写实",
            "props": ["旧收音机"],
        }
        next(block for block in blocks if block["kind"] == "screenplay")["content"] = {
            "scenes": [{
                "scene_number": 1,
                "heading": "INT. 车站大厅 - NIGHT",
                "location": "车站大厅",
                "shots": [{
                    "name": "收音机特写",
                    "shot_type": "close_up",
                    "description": "Ada 转动旧收音机旋钮。",
                    "dialogue_blocks": [{"character": "Ada", "text": "你能听见我吗？"}],
                }],
            }],
        }
        session_file.write_text(json.dumps(session_data, ensure_ascii=False, indent=2), encoding="utf-8")

        screenplay = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{creative_plan['id']}/screenplay-plans",
        )
        self.assertEqual(screenplay.status_code, 201, screenplay.text)
        screenplay_plan = screenplay.json()["screenplay_plans"][0]
        extracted = self.client.post(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}/asset-plans",
        )
        self.assertEqual(extracted.status_code, 201, extracted.text)
        asset_plan = extracted.json()["asset_plans"][0]
        by_kind_name = {(item["kind"], item["name"]): item for item in asset_plan["items"]}

        ada = by_kind_name[("character", "Ada")]
        self.assertEqual(ada["match_type"], "candidate")
        self.assertTrue(any("同名" in conflict for conflict in ada["conflicts"]))
        self.assertEqual(len(ada["candidates"]), 2)
        station = by_kind_name[("location", "车站大厅")]
        self.assertEqual(station["match_type"], "exact")
        self.assertIn("唯一同名", station["reasons"][0])
        radio = by_kind_name[("prop", "旧收音机")]
        self.assertEqual(radio["match_type"], "exact")
        self.assertTrue(any("主图" in conflict for conflict in radio["conflicts"]))
        wardrobe = by_kind_name[("wardrobe", "红色外套")]
        self.assertEqual(wardrobe["match_type"], "new")
        self.assertFalse(wardrobe["proposed_asset"]["safe_to_create"])
        style = by_kind_name[("style", "胶片写实")]
        self.assertEqual(style["match_type"], "new")
        self.assertTrue(all(item["decision"] == "pending" for item in asset_plan["items"]))
        self.assertEqual(assets_path.read_text(encoding="utf-8"), original_assets)

    def test_prompt_plan_compiles_editable_driver_request_and_reference_order(self):
        assets = [
            {"id": "location-station", "type": "location", "name": "车站大厅", "primary_image": "/assets/demo/station.png"},
            {"id": "character-ada", "type": "character", "name": "Ada", "primary_image": "/assets/demo/ada.png"},
        ]
        assets_path = self.project_dir / "assets.json"
        assets_path.write_text(json.dumps(assets, ensure_ascii=False, indent=2), encoding="utf-8")
        original_assets = assets_path.read_text(encoding="utf-8")

        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        creative = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans",
            json={"idea": "Ada 在车站寻找一台会说话的收音机"},
        ).json()
        creative_plan = creative["creative_plans"][0]
        session_file = self.project_dir / "director_sessions.json"
        session_data = json.loads(session_file.read_text(encoding="utf-8"))
        blocks = next(item for item in session_data[0]["creative_plans"] if item["id"] == creative_plan["id"])["blocks"]
        screenplay_block = next(block for block in blocks if block["kind"] == "screenplay")
        screenplay_block["content"] = {
            "scenes": [{
                "scene_number": 1,
                "name": "车站夜班",
                "location": "车站大厅",
                "description": "深夜的车站只剩下自动售票机的灯光。",
                "shots": [{
                    "name": "Ada 寻找收音机",
                    "shot_type": "close_up",
                    "description": "Ada 的手拨动收音机旋钮。",
                    "character_asset_ids": ["character-ada"],
                }],
            }],
        }
        session_file.write_text(json.dumps(session_data, ensure_ascii=False, indent=2), encoding="utf-8")

        screenplay = self.client.post(
            f"/director/demo/sessions/{session_id}/creative-plans/{creative_plan['id']}/screenplay-plans",
        )
        screenplay_plan = screenplay.json()["screenplay_plans"][0]
        prompt = self.client.post(
            f"/director/demo/sessions/{session_id}/screenplay-plans/{screenplay_plan['id']}/prompt-plans",
            json={"model_id": "qwen_image", "model_capabilities": {"width": 1024, "supports_negative": True}, "negative_prompt": "manual negative"},
        )
        self.assertEqual(prompt.status_code, 201, prompt.text)
        prompt_plan = prompt.json()["prompt_plans"][0]
        self.assertEqual(prompt_plan["model_id"], "qwen_image")
        self.assertEqual(len(prompt_plan["entries"]), 1)
        entry = prompt_plan["entries"][0]
        self.assertIn("Ada 的手拨动收音机旋钮", entry["positive_prompt"])
        self.assertEqual(entry["negative_prompt"], "manual negative")
        self.assertEqual([item["asset_id"] for item in entry["reference_order"]], ["location-station", "character-ada"])
        self.assertEqual(entry["driver_request"]["prompt"], entry["positive_prompt"])
        self.assertEqual(entry["driver_request"]["reference_image_paths"], ["/assets/demo/station.png", "/assets/demo/ada.png"])

        entry["positive_prompt"] = "手工修改后的镜头提示词"
        entry["negative_prompt"] = "手工负向词"
        entry["reference_order"] = list(reversed(entry["reference_order"]))
        updated = self.client.put(
            f"/director/demo/sessions/{session_id}/prompt-plans/{prompt_plan['id']}",
            json={"entries": [entry]},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        updated_entry = updated.json()["prompt_plans"][0]["entries"][0]
        self.assertEqual(updated_entry["driver_request"]["prompt"], "手工修改后的镜头提示词")
        self.assertEqual(updated_entry["driver_request"]["negative_prompt"], "手工负向词")
        self.assertEqual(updated_entry["driver_request"]["reference_asset_ids"], ["character-ada", "location-station"])
        self.assertFalse((self.project_dir / "scenes.json").exists())
        self.assertFalse((self.project_dir / "shots.json").exists())
        self.assertEqual(assets_path.read_text(encoding="utf-8"), original_assets)

    def test_change_set_requires_decisions_confirmation_and_supports_undo(self):
        scenes_path = self.project_dir / "scenes.json"
        shots_path = self.project_dir / "shots.json"
        assets_path = self.project_dir / "assets.json"
        scenes_path.write_text(json.dumps([{"id": "scene-1", "description": "旧场景"}], ensure_ascii=False), encoding="utf-8")
        shots_path.write_text(json.dumps([{"id": "shot-1", "scene_id": "scene-1", "name": "旧镜头"}], ensure_ascii=False), encoding="utf-8")
        assets_path.write_text(json.dumps([{"id": "asset-1", "description": "旧素材"}], ensure_ascii=False), encoding="utf-8")
        original_scenes = scenes_path.read_text(encoding="utf-8")
        original_shots = shots_path.read_text(encoding="utf-8")
        original_assets = assets_path.read_text(encoding="utf-8")

        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        created = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets",
            json={
                "title": "第一场修订建议",
                "source": "test-agent",
                "changes": [
                    {"entity_type": "scene", "entity_id": "scene-1", "field_path": "description", "before": "旧场景", "after": "新场景", "reason": "强化冲突"},
                    {"entity_type": "shot", "entity_id": "shot-1", "field_path": "name", "before": "旧镜头", "after": "新镜头", "reason": "改成特写"},
                    {"entity_type": "asset", "entity_id": "asset-1", "field_path": "description", "before": "旧素材", "after": "新素材", "reason": "待确认素材描述"},
                ],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        change_set = created.json()["change_sets"][0]
        self.assertEqual({change["status"] for change in change_set["changes"]}, {"pending"})
        self.assertEqual(scenes_path.read_text(encoding="utf-8"), original_scenes)

        accepted_ids = []
        for change in change_set["changes"][:2]:
            decided = self.client.post(
                f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/changes/{change['id']}/decision",
                json={"status": "accepted"},
            )
            self.assertEqual(decided.status_code, 200, decided.text)
            accepted_ids.append(change["id"])
        rejected = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/changes/{change_set['changes'][2]['id']}/decision",
            json={"status": "rejected"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)

        no_confirm = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/apply",
            json={"confirm": False},
        )
        self.assertEqual(no_confirm.status_code, 400)
        self.assertEqual(scenes_path.read_text(encoding="utf-8"), original_scenes)

        applied = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/apply",
            json={"confirm": True, "change_ids": accepted_ids},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(json.loads(scenes_path.read_text(encoding="utf-8"))[0]["description"], "新场景")
        self.assertEqual(json.loads(shots_path.read_text(encoding="utf-8"))[0]["name"], "新镜头")
        self.assertEqual(assets_path.read_text(encoding="utf-8"), original_assets)
        self.assertEqual(applied.json()["session"]["change_sets"][0]["status"], "applied")

        no_undo_confirm = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/undo",
            json={"confirm": False},
        )
        self.assertEqual(no_undo_confirm.status_code, 400)
        undone = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/undo",
            json={"confirm": True},
        )
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(json.loads(scenes_path.read_text(encoding="utf-8")), json.loads(original_scenes))
        self.assertEqual(json.loads(shots_path.read_text(encoding="utf-8")), json.loads(original_shots))
        statuses = {change["status"] for change in undone.json()["session"]["change_sets"][0]["changes"]}
        self.assertEqual(statuses, {"accepted", "rejected"})

        scenes_path.write_text(json.dumps([{"id": "scene-1", "description": "外部改动"}], ensure_ascii=False), encoding="utf-8")
        conflict = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/apply",
            json={"confirm": True},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_change_set_supports_timeline_object_fields(self):
        timeline_path = self.project_dir / "timeline.json"
        original_timeline = {
            "projectId": "demo",
            "fps": 24,
            "format": {"aspectRatio": "16:9", "width": 1920, "height": 1080},
            "videoTracks": [],
            "audioTracks": [],
        }
        timeline_path.write_text(json.dumps(original_timeline, ensure_ascii=False), encoding="utf-8")

        session_id = self.client.post("/director/demo/sessions", json={}).json()["id"]
        created = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets",
            json={
                "changes": [{
                    "entity_type": "timeline",
                    "entity_id": "demo",
                    "field_path": "format.width",
                    "before": 1920,
                    "after": 1280,
                }],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        change_set = created.json()["change_sets"][0]
        change_id = change_set["changes"][0]["id"]
        decided = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/changes/{change_id}/decision",
            json={"status": "accepted"},
        )
        self.assertEqual(decided.status_code, 200, decided.text)
        applied = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/apply",
            json={"confirm": True},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(json.loads(timeline_path.read_text(encoding="utf-8"))["format"]["width"], 1280)
        undone = self.client.post(
            f"/director/demo/sessions/{session_id}/change-sets/{change_set['id']}/undo",
            json={"confirm": True},
        )
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(json.loads(timeline_path.read_text(encoding="utf-8")), original_timeline)


if __name__ == "__main__":
    unittest.main()
