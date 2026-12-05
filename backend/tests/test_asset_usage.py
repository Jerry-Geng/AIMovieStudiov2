import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from api import routes_assets
from core.logic.asset_usage import build_asset_usage


class AssetUsageTest(unittest.IsolatedAsyncioTestCase):
    cast = {
        "id": "cast", "type": "character", "name": "Ada", "primary_image": "/synthetic/ada-v2.png",
        "character_sheet_path": "/synthetic/sheet.png", "use_character_sheet_for_generation": True,
        "primary_image_versions": [
            {"version": 1, "image_url": "/synthetic/ada-v1.png"},
            {"version": 2, "image_url": "/synthetic/ada-v2.png"},
        ],
    }
    binding = {"asset_id": "cast", "image_path": "/synthetic/snapshot.png"}
    scene = {
        "id": "scene", "name": "INT. Atrium - DAY", "sequence_order": 1,
        "defaults": {"hero_cast_id": "cast"},
        "reference_assets": [{"asset_id": "cast", "asset_type": "character"}],
        "script_breakdown": [
            {"name": "Selected", "character_asset_ids": ["cast"], "prop_asset_ids": ["key"]},
            {"name": "Dialogue", "dialogue_blocks": [{"character": " ADA "}]},
            {"name": "Excluded", "character_asset_ids": [], "dialogue_blocks": [{"character": "Ada"}]},
        ],
    }

    def test_scene_inheritance_and_plan_selection_are_tracked_independently(self):
        atrium = {"id": "place", "type": "location", "name": "Atrium", "primary_image": "/synthetic/atrium.png"}
        key = {"id": "key", "type": "prop", "name": "Key"}
        assets = [self.cast, atrium, key]
        usage = build_asset_usage(self.cast, assets, [self.scene], [])
        self.assertEqual(usage["scenes"][0]["sources"], ["scene_default", "scene_reference"])
        self.assertEqual(
            [(row["plan_index"], row["sources"]) for row in usage["plans"]],
            [(0, ["plan_selection"]), (1, ["dialogue_match"])],
        )
        self.assertEqual(build_asset_usage(atrium, assets, [self.scene], [])["scenes"][0]["sources"], ["heading_match"])
        self.assertEqual(build_asset_usage(key, assets, [self.scene], [])["plans"][0]["plan_index"], 0)
        duplicate_cast = dict(self.cast, id="second-ada")
        usage = build_asset_usage(self.cast, [*assets, duplicate_cast], [self.scene], [])
        self.assertEqual([row["plan_index"] for row in usage["plans"]], [0])

    def test_only_actual_shot_bindings_report_reference_source_and_version(self):
        refs = [self.binding]
        shots = [
            {"id": "unbound", "scene_id": "scene", "screenplay_assets": refs},
            {"id": "legacy", "scene_id": "removed-scene", "assets": refs},
            {
                "id": "locked", "scene_id": "scene", "sequence_order": 2, "hidden": True,
                "assets": [dict(self.binding, primary_image_pin={"version": 1, "image_url": "/synthetic/ada-v1.png"})],
                "scene_asset_ids": ["cast"], "shot_asset_ids": ["cast"],
                "screenplay_assets": refs, "excluded_screenplay_asset_ids": ["cast"],
            },
            {
                "id": "synced", "scene_id": "scene", "sequence_order": 1,
                "assets": refs, "screenplay_assets": refs,
            },
        ]
        matched = build_asset_usage(self.cast, [self.cast], [self.scene], shots)["shots"]
        self.assertEqual([row["shot_id"] for row in matched], ["synced", "locked", "legacy"])
        synced, locked, legacy = matched
        self.assertEqual((synced["sources"], synced["reference_kind"]), (["plan_synced"], "sheet"))
        self.assertEqual(locked["sources"], ["scene_inherited", "shot_manual"])
        self.assertEqual((locked["reference_kind"], locked["reference_version"], locked["hidden"]), ("pinned", 1, True))
        self.assertIsNone(legacy["scene_id"])
        self.assertEqual(legacy["sources"], ["existing_binding"])

    def test_current_primary_and_legacy_fallback(self):
        shot = {"id": "shot", "assets": [self.binding]}
        for image, expected, version in [
            (self.cast["primary_image"], "current", 2),
            (None, "snapshot", None),
        ]:
            cast = dict(self.cast, primary_image=image, use_character_sheet_for_generation=False)
            row = build_asset_usage(cast, [cast], [], [shot])["shots"][0]
            self.assertEqual((row["reference_kind"], row["reference_version"]), (expected, version))
        cast = dict(self.cast, primary_image=None, use_character_sheet_for_generation=False)
        shot["assets"] = [{"asset_id": "cast"}]
        self.assertEqual(build_asset_usage(cast, [cast], [], [shot])["shots"][0]["reference_kind"], "missing")

    async def test_usage_route_reads_only_the_current_projects_metadata(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(routes_assets, "VAULT_DIR", Path(directory)):
            project = Path(directory) / "demo"
            project.mkdir()
            entries = {
                "assets": [self.cast, dict(self.cast, id="foreign-asset", project_id="other")],
                "scenes": [self.scene, dict(self.scene, id="foreign-scene", project_id="other")],
                "shots": [
                    {"id": "local", "project_id": "demo", "assets": [self.binding]},
                    {"id": "foreign", "project_id": "other", "assets": [self.binding]},
                ],
            }
            for name, rows in entries.items():
                (project / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
            app = FastAPI()
            app.include_router(routes_assets.router, prefix="/assets")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
                usage = (await client.get("/assets/demo/cast/usage")).raise_for_status().json()
                self.assertEqual([row["scene_id"] for row in usage["scenes"]], ["scene"])
                self.assertEqual([row["shot_id"] for row in usage["shots"]], ["local"])
                self.assertEqual((await client.get("/assets/demo/foreign-asset/usage")).status_code, 404)
                self.assertEqual((await client.get("/assets/missing/cast/usage")).status_code, 404)
            self.assertEqual(list(Path(directory).iterdir()), [project])
            self.assertEqual({path.name for path in project.iterdir()}, {f"{name}.json" for name in entries})
            for name, rows in entries.items():
                self.assertEqual(json.loads((project / f"{name}.json").read_text(encoding="utf-8")), rows)
