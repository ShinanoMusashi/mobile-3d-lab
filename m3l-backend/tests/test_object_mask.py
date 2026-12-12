import cv2
import numpy as np
import pytest

from m3l_backend.object_mask import segment_candidate


def test_segment_rectangle_returns_rgb_overlay_and_mask():
    image = np.full((120, 120, 3), (35, 70, 110), dtype=np.uint8)
    cv2.circle(image, (60, 60), 22, (220, 45, 45), -1)
    original = image.copy()
    mask, overlay, report = segment_candidate(image, (.2, .2, .6, .6))
    expected = np.zeros((120, 120), dtype=np.uint8)
    cv2.circle(expected, (60, 60), 22, 1, -1)
    expected = expected.astype(bool)
    assert mask.dtype == np.bool_
    assert np.count_nonzero(mask & expected) / np.count_nonzero(mask | expected) > .9
    assert not mask[:24].any()
    assert overlay.shape == image.shape and overlay.dtype == np.uint8
    assert np.array_equal(image, original)
    assert not np.array_equal(overlay, image)
    assert report['foregroundPixels'] == int(mask.sum())
    assert report['boxPixels'] == [24, 24, 72, 72]


@pytest.mark.parametrize('roi', [(0, .1, .8, .8), (.1, .1, 1, .8),
                                  (.1, .1, .001, .001), (float('nan'), .1, .5, .5),
                                  (.1, .1, -.5, .5), (True, .1, .5, .5), (.1, .1, .5)])
def test_invalid_rectangle_fails(roi):
    with pytest.raises(ValueError):
        segment_candidate(np.zeros((120, 120, 3), dtype=np.uint8), roi)


def test_flat_image_reports_no_foreground():
    with pytest.raises(ValueError):
        segment_candidate(np.zeros((80, 80, 3), dtype=np.uint8), (.2, .2, .6, .6))


def test_image_validation():
    with pytest.raises(ValueError):
        segment_candidate(np.zeros((80, 80), dtype=np.uint8), (.2, .2, .6, .6))
