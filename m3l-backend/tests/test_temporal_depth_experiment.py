"""时序深度尺度实验的单元测试，使用合成射线，不读真实扫描。"""
import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from temporal_depth_experiment import estimate_scale, inside, residual


class TemporalDepthExperimentTests(unittest.TestCase):

    def test_scale_with_real_camera_motion_and_outliers(self):
        rng = np.random.default_rng(4)
        v1 = rng.uniform(0.2, 1.7, (40, 3))
        motion = np.array([0.09, -0.03, 0.04])
        old = 0.7
        expected = 0.55
        v2 = (old * v1 - motion) / expected
        v2[:5] *= 0.4
        estimated, quality = estimate_scale(v1, v2, motion, old, smoothing=1)
        self.assertAlmostEqual(estimated, expected, places=6)
        self.assertGreater(quality["candidates"], 30)
        valid = np.arange(40) >= 5
        self.assertLess(residual(v1, v2, motion, old, estimated, valid)[0], 1e-10)
        self.assertGreater(residual(v1, v2, motion, old, old, valid)[0], 0.1)

    def test_zero_baseline_cannot_be_recovered_from_matching_by_itself(self):
        v1 = np.tile([0.2, 0.1, 1.0], (20, 1))
        v2 = v1 * 2
        a, _ = estimate_scale(v1, v2, np.zeros(3), 0.8, smoothing=1, max_step=0.6)
        b, _ = estimate_scale(v1, v2, np.zeros(3), 0.4, smoothing=1, max_step=0.6)
        self.assertAlmostEqual(a, 0.4)
        self.assertAlmostEqual(b, 0.2)

    def test_insufficient_and_inconsistent_evidence_rejected(self):
        a = np.tile([0, 0, 1.0], (20, 1))
        with self.assertRaisesRegex(ValueError, "Only"):
            estimate_scale(a[:4], a[:4], np.zeros(3), 1)
        b = a.copy()
        b[10:] *= 4
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            estimate_scale(a, b, np.zeros(3), 1)

    def test_step_is_limited_and_smoothing_positive(self):
        a = np.tile([0, 0, 1.0], (20, 1))
        b = a / 3
        scale, quality = estimate_scale(
            a, b, np.zeros(3), 1, smoothing=0.5, max_step=0.4
        )
        self.assertTrue(quality["limited"])
        self.assertAlmostEqual(scale, np.sqrt(1.4))

    def test_boxes_use_both_normalized_pixel_axes(self):
        points = np.array([[20.0, 40.0], [49.0, 79.0], [70.0, 50.0]])
        np.testing.assert_array_equal(
            inside(points, [0.1, 0.2, 0.5, 0.8], (100, 100)), [True, True, False]
        )


if __name__ == "__main__":
    unittest.main()
