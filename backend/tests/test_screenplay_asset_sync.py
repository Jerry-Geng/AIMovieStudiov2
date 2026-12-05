import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_scenes, routes_shots
from core.logic.screenplay_assets import build_screenplay_assets


def card(asset_id, kind, name=None, image=True):
    return {
        "id": asset_id,
        "type": kind,
        "name": name or asset_id,
        "primary_image": f"/assets/demo/{asset_id}.png" if image else None,
    }


def ref(asset_id, kind, retention="fully_preserved"):
    return {
        "asset_id": asset_id,
        "asset_type": kind,
        "asset_name": asset_id,
        "image_path": f"/assets/demo/{asset_id}.png",
        "retention": retention,
    }


class ScreenplayAssetSyncTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        vault = Path(work.name)
        for module in (routes_scenes, routes_shots):
            override = patch.object(module, "VAULT_DIR", vault)
            override.start()
            self.addCleanup(override.stop)
        self.project = "demo"
        self.asset_cards = [
            card("actor", "character", "Aki"),
            card("replacement", "character", "Rin"),
            card("prop", "prop"),
            card("room", "location"),
            card("manual", "prop"),
        ]
        self.plan = {
            "name": "Shot one", "shot_type": "medium",
            "character_asset_ids": ["actor"], "prop_asset_ids": ["prop"],
        }
        self.scene = {
            "id": "scene", "name": "INT. room - DAY",
            "reference_assets": [ref("room", "location")],
            "script_breakdown": [self.plan],
        }
        routes_scenes._save_scenes(self.project, [self.scene, {"id": "other", "name": "Other"}])
        self.assets_path = vault / "demo" / "assets.json"
        self.assets_path.write_text(json.dumps(self.asset_cards))

        app = FastAPI()
        app.include_router(routes_scenes.router, prefix="/scenes")
        app.include_router(routes_shots.router, prefix="/shots")
        self.client = self.enterContext(TestClient(app))

    def create(self, assets=(), from_plan=True):
        request = {
            "project_id": self.project,
            "scene_id": self.scene["id"],
            "name": self.plan["name"],
            "assets": list(assets),
        }
        if from_plan:
            request["script_breakdown_index"] = 0
        return self.client.post("/shots/", json=request).raise_for_status().json()

    def update(self, shot, **fields):
        return self.client.put(f"/shots/demo/{shot['id']}", json=fields).raise_for_status().json()

    def sync(self, shot):
        return self.client.post(
            f"/shots/demo/{shot['id']}/sync-screenplay-assets",
            params={"scene_id": "scene", "index": 0},
        ).raise_for_status().json()

    def save_plan(self, **fields):
        self.plan = {**self.plan, **fields}
        return self.client.put(
            "/scenes/demo/scene/script-breakdown", json={"script_breakdown": [self.plan]},
        ).raise_for_status().json()

    def read(self, shot):
        return self.client.get(f"/shots/demo/{shot['id']}").raise_for_status().json()

    @staticmethod
    def refs(shot):
        return {asset["asset_id"]: asset for asset in shot["assets"]}

    def test_plan_replacement_removes_only_managed_assets(self):
        shot = self.create([ref("manual", "prop")])
        generated = self.create()
        self.update(generated, status="frame_generated", frame_image_path="/synthetic/accepted.png")

        result = self.save_plan(character_asset_ids=["replacement"], prop_asset_ids=[])
        self.assertEqual(result["shots_synced"], 1)
        updated = self.read(shot)
        self.assertEqual(set(self.refs(updated)), {"replacement", "manual", "room"})
        self.assertEqual(updated["shot_asset_ids"], ["manual"])
        self.assertEqual(set(self.refs(self.read(generated))), {"actor", "prop", "room"})
        self.assertEqual(self.sync(updated), {"linked": 0, "removed": 0})

    def test_manual_override_and_removal_are_preserved(self):
        shot = self.create()
        assets = [
            {**item, "retention": "weak_reference"} if item["asset_id"] == "actor" else item
            for item in shot["assets"] if item["asset_id"] != "prop"
        ]
        self.update(shot, assets=assets)
        self.sync(shot)
        self.save_plan(character_asset_ids=[])
        updated = self.read(shot)
        self.assertNotIn("prop", self.refs(updated))
        self.assertEqual(self.refs(updated)["actor"]["retention"], "weak_reference")
        self.assertEqual(updated["shot_asset_ids"], ["actor"])
        self.assertEqual(updated["excluded_screenplay_asset_ids"], ["prop"])

    def test_same_reference_can_be_owned_by_scene_and_plan(self):
        self.client.post("/scenes/demo/scene/reference-assets", json=ref(
            "prop", "prop", "attribute_transfer",
        )).raise_for_status()
        shot = self.create()
        self.assertEqual(self.refs(shot)["prop"]["retention"], "attribute_transfer")
        self.save_plan(prop_asset_ids=[])
        self.assertIn("prop", self.refs(self.read(shot)))
        self.save_plan(prop_asset_ids=["prop"])
        self.client.delete("/scenes/demo/scene/reference-assets/prop").raise_for_status()
        self.assertEqual(self.refs(self.read(shot))["prop"]["retention"], "fully_preserved")

    def test_old_bindings_stay_manual_and_scene_move_clears_plan_link(self):
        legacy = self.create([ref("actor", "character")], from_plan=False)
        self.sync(legacy)
        self.save_plan(character_asset_ids=[], prop_asset_ids=[])
        self.assertIn("actor", self.refs(self.read(legacy)))
        moved = self.update(legacy, scene_id="other")
        self.assertIsNone(moved["script_breakdown_index"])
        self.assertNotIn("screenplay_assets", moved)
        stale = self.client.post(
            f"/shots/demo/{legacy['id']}/sync-screenplay-assets",
            params={"scene_id": "scene", "index": 0},
        )
        self.assertEqual(stale.status_code, 409)

    def test_late_reference_image_is_filled_without_replacing_a_snapshot(self):
        self.asset_cards[0]["primary_image"] = None
        self.assets_path.write_text(json.dumps(self.asset_cards))
        shot = self.create()
        self.assertNotIn("actor", self.refs(shot))

        self.asset_cards[0]["primary_image"] = "/assets/demo/first.png"
        self.assets_path.write_text(json.dumps(self.asset_cards))
        self.assertEqual(self.sync(shot), {"linked": 1, "removed": 0})
        self.asset_cards[0]["primary_image"] = "/assets/demo/second.png"
        self.assets_path.write_text(json.dumps(self.asset_cards))
        self.assertEqual(self.sync(shot), {"linked": 0, "removed": 0})
        self.assertEqual(self.refs(self.read(shot))["actor"]["image_path"], "/assets/demo/first.png")

    def test_dialogue_name_match_is_unique_and_explicit_empty_disables_it(self):
        implicit = {"dialogue_blocks": [{"character": "  AKI "}]}
        matches = build_screenplay_assets(implicit, self.scene, self.asset_cards)
        self.assertEqual([item["asset_id"] for item in matches], ["actor"])
        ambiguous_cards = self.asset_cards + [card("second-actor", "character", "Aki")]
        self.assertEqual(build_screenplay_assets(implicit, self.scene, ambiguous_cards), [])
        self.assertEqual(build_screenplay_assets(
            {**implicit, "character_asset_ids": []}, self.scene, self.asset_cards,
        ), [])
