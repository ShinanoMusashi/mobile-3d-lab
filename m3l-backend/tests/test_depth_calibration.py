"""Tests for optional experimental calibration; no scan, video or model needed."""
import importlib.util
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_depth.py"
spec = importlib.util.spec_from_file_location("calibrate_depth", SCRIPT)
calibration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calibration)


def test_scale_fit_resists_a_minority_of_incorrect_matches():
    # With displacement -0.1 m and predicted vector 0.2 m, scale 0.5 aligns
    # each inlier; 4 of 25 feature correspondences are intentionally wrong.
    pair = {
        "mask": np.ones(25, dtype=bool),
        "camera_delta": np.array([-0.1, 0.0, 0.0]),
        "direction_delta": np.tile([0.2, 0.0, 0.0], (25, 1)),
    }
    pair["direction_delta"][:4] = [0.8, 0.3, 0.2]

    scale = calibration.fit_scale(pair)

    assert scale == pytest.approx(0.5, abs=0.002)
    assert np.median(calibration.errors(pair, scale)) < 1e-6
    assert np.median(calibration.errors(pair, 1.0)) > 0.09


def test_frame_selection_rejects_train_validation_overlap():
    frames = [{"videoTime": i * 0.1, "trackingState": "normal"} for i in range(10)]

    # 0.2 and 0.201 seconds resolve to the same source frame.
    with pytest.raises(ValueError, match="four distinct"):
        calibration.nearest_frames(frames, [0.1, 0.2, 0.201, 0.3])

    selected = calibration.nearest_frames(frames, [0.1, 0.2, 0.4, 0.5])
    assert len({index for index, _ in selected}) == 4


def test_frame_selection_rejects_untracked_or_out_of_range_frames():
    frames = [{"videoTime": i * 0.1, "trackingState": "normal"} for i in range(10)]
    frames[4]["trackingState"] = "limited"

    with pytest.raises(ValueError, match="normal tracking"):
        calibration.nearest_frames(frames, [0.1, 0.2, 0.4, 0.5])
    with pytest.raises(ValueError, match="recorded video times"):
        calibration.nearest_frames(frames, [0.1, 0.2, 0.3, 10.0])
