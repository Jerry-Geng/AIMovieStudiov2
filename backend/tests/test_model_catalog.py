import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import routes_model_catalog
from core.drivers.base import DriverCategory, DriverInfo


class ModelCatalogRouteTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(routes_model_catalog.router, prefix="/model-catalog")
        self.client = TestClient(app)

    def test_aggregates_generation_and_service_capabilities(self):
        image = DriverInfo(
            driver_id="synthetic-image",
            display_name="Synthetic Image",
            category=DriverCategory.LOCAL,
            supported_features=["text_to_image", "image_to_image"],
            max_width=2048,
            max_height=1536,
            max_reference_images=2,
            max_total_references=2,
            supports_loras=True,
        )
        with patch.object(routes_model_catalog, "list_image_drivers", return_value=[image]), \
             patch.object(routes_model_catalog, "list_video_drivers", return_value=[]), \
             patch.object(routes_model_catalog, "list_audio_drivers", return_value=[]), \
             patch.object(routes_model_catalog, "_has_ffmpeg", return_value=True), \
             patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False):
            response = self.client.get("/model-catalog")

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["version"], 1)
        by_id = {item["model_id"]: item for item in payload["models"]}
        self.assertEqual(by_id["synthetic-image"]["max_reference_images"], 2)
        self.assertTrue(by_id["synthetic-image"]["supports_loras"])
        self.assertEqual(by_id["director-text"]["entry_type"], "service")
        self.assertTrue(by_id["director-text"]["available"])
        self.assertIn("ffmpeg-timeline", by_id)

    def test_filters_by_reference_resolution_duration_audio_and_lora(self):
        video = DriverInfo(
            driver_id="synthetic-video",
            display_name="Synthetic Video",
            category=DriverCategory.LOCAL,
            supported_features=["image_to_video", "audio_lock"],
            max_width=2048,
            max_height=1080,
            max_duration_seconds=8,
            max_reference_images=3,
            max_reference_audio=1,
            max_total_references=4,
            supports_loras=True,
        )
        too_short = video.model_copy(update={
            "driver_id": "too-short",
            "display_name": "Too Short",
            "max_duration_seconds": 4,
        })
        with patch.object(routes_model_catalog, "list_image_drivers", return_value=[]), \
             patch.object(routes_model_catalog, "list_video_drivers", return_value=[video, too_short]), \
             patch.object(routes_model_catalog, "list_audio_drivers", return_value=[]), \
             patch.object(routes_model_catalog, "_has_ffmpeg", return_value=False):
            response = self.client.get("/model-catalog", params={
                "modality": "video",
                "min_reference_images": 2,
                "min_width": 1920,
                "min_height": 1080,
                "min_duration_seconds": 8,
                "requires_audio_input": "true",
                "requires_loras": "true",
            })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["model_id"] for item in response.json()["models"]], ["synthetic-video"])


if __name__ == "__main__":
    unittest.main()
