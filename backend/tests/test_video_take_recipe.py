"""Run with PYTHONPATH=backend python -m unittest discover -s backend/tests."""
import copy
import unittest

from core.logic.video_take_recipe import restore_draft_request
from core.schemas.shot import ShotVideoGenerateRequest


class ApprovedDraftRecipeTests(unittest.TestCase):
    def setUp(self):
        self.request = ShotVideoGenerateRequest(
            project_id="project", shot_id="shot", model_id="model",
            prompt="Changed description", duration_seconds=12,
            first_frame_path="/changed.png", source_draft_take_id="draft",
        )
        self.saved = {
            "prompt": "Approved resolved prompt", "negative_prompt": "blur",
            "model_id": "model", "mode": "r2v", "duration_seconds": 4.5,
            "seed": 0, "aspect_ratio": "9:16",
            "first_frame_path": "/approved.png", "last_frame_path": "/last.png",
            "reference_image_paths": ["/identity.png"],
            "reference_audio_path": "/voice.wav", "reference_video_path": "/motion.mp4",
            "extra_params": {"steps": 10}, "camera_movement": {"preset": "pan_left"},
            "resolution": "fast",
        }
        self.draft = {
            "id": "draft", "model_id": "model", "resolution": "fast",
            "approved_for_final": True, "generation_request": self.saved,
        }
        self.shot = {"video_takes": [self.draft]}

    def test_replays_resolved_inputs_and_preserves_origin(self):
        before = copy.deepcopy(self.shot)
        restored = restore_draft_request(self.request, self.shot)
        for field, expected in self.saved.items():
            if field != "resolution":
                self.assertEqual(getattr(restored, field), expected, field)
        self.assertEqual(restored.resolution, "native")
        self.assertTrue(restored.skip_continuity)
        self.assertEqual(restored.prompt_override, self.saved["prompt"])
        self.assertEqual(restored.source_draft_take_id, "draft")
        self.assertEqual(restored.shot_id, "shot")
        self.assertEqual(self.shot, before)

    def test_rejects_revoked_missing_or_wrong_model_draft(self):
        for update in ({"approved_for_final": False}, {"model_id": "other"}, {"resolution": "native"}, {"id": "deleted"}):
            with self.subTest(update=update):
                with self.assertRaises(ValueError):
                    restore_draft_request(self.request, {"video_takes": [{**self.draft, **update}]})

    def test_legacy_take_preserves_known_settings(self):
        legacy = {
            "id": "draft", "model_id": "model", "resolution": "fast", "approved_for_final": True,
            "prompt": "Legacy prompt", "seed": 0, "mode": "i2v",
            "reference_image_paths": ["/legacy.png"], "camera_movement": {"preset": "static"},
        }
        restored = restore_draft_request(self.request, {"video_takes": [legacy]})
        self.assertEqual(restored.seed, 0)
        self.assertEqual(restored.prompt, "Legacy prompt")
        self.assertEqual(restored.reference_image_paths, ["/legacy.png"])
        self.assertEqual(restored.duration_seconds, 12)
        self.assertEqual(restored.first_frame_path, "/changed.png")

    def test_incomplete_snapshot_fails_validation(self):
        self.draft["generation_request"] = {}
        with self.assertRaises(ValueError):
            restore_draft_request(self.request, self.shot)

    def test_normal_requests_are_unchanged(self):
        request = self.request.model_copy(update={"source_draft_take_id": None})
        self.assertIs(restore_draft_request(request, self.shot), request)


if __name__ == "__main__":
    unittest.main()
