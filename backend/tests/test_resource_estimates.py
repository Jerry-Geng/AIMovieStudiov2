import unittest

from core.logic.resource_estimates import attach_estimate_metadata, estimate_resource


class ResourceEstimateTest(unittest.TestCase):
    def test_batch_estimate_accounts_for_concurrency_waves(self):
        estimate = estimate_resource(
            model_id="qwen_image",
            display_name="Qwen Image",
            modality="image",
            category="local",
            count=3,
            width=1024,
            height=1024,
        )
        self.assertEqual(estimate.concurrency_limit, 1)
        # 本地 profile 的并发上限为 1，因此三项任务会形成三轮墙钟时间，
        # 但总计算时间仍等于三轮墙钟时间，而不是再额外乘一次批次数。
        self.assertEqual(estimate.estimated_compute_seconds, estimate.estimated_wall_seconds)
        self.assertEqual(estimate.estimated_vram_gb, 20.0)
        self.assertTrue(any("concurrency waves" in warning for warning in estimate.warnings))

    def test_response_metadata_keeps_estimate_and_actual_observation(self):
        estimate = estimate_resource(
            model_id="ltx_video_2_3",
            display_name="LTX Video 2.3",
            modality="video",
            category="local",
            duration_seconds=5,
            resolution_tier="fast",
        )
        metadata = attach_estimate_metadata(
            {"provider": "synthetic"},
            estimate,
            submitted_at="2026-12-05T00:00:00Z",
            observed_at="2026-12-05T00:01:02Z",
            status="completed",
        )
        self.assertEqual(metadata["provider"], "synthetic")
        self.assertEqual(metadata["resource_estimate"]["model_id"], "ltx_video_2_3")
        self.assertEqual(metadata["resource_actual"]["status"], "completed")
        self.assertEqual(metadata["resource_actual"]["elapsed_seconds"], 62.0)


if __name__ == "__main__":
    unittest.main()
