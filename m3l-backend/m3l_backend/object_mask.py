"""Experimental, per-frame rectangle-prompted object mask proposals.

The rectangle is only a hint to GrabCut. These outputs require visual review;
bright reflections, occlusion and similar-coloured background can be wrong.
"""
from collections.abc import Sequence
import math

import cv2
import numpy as np


def segment_candidate(image_rgb: np.ndarray, roi: Sequence[float]) -> tuple[np.ndarray, np.ndarray, dict]:
    """Return (boolean mask, RGB overlay, diagnostics) for one image and ROI.

    roi is (x, y, width, height), normalized to the unrotated image dimensions.
    A non-trivial background margin is required; no mask is propagated to other
    frames and no semantic object identity or mask accuracy is asserted.
    """
    if (not isinstance(image_rgb, np.ndarray) or image_rgb.dtype != np.uint8
            or image_rgb.ndim != 3 or image_rgb.shape[2] != 3):
        raise ValueError('图像必须为 RGB uint8 格式。')
    height, width = image_rgb.shape[:2]
    if min(height, width) < 12 or height * width > 4_000_000:
        raise ValueError('图像尺寸不受支持。')
    try:
        if len(roi) != 4 or any(isinstance(v, (bool, np.bool_)) for v in roi):
            raise ValueError
        x, y, rw, rh = (float(v) for v in roi)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('选框必须包含四个归一化数值。') from None
    if (not all(math.isfinite(v) for v in (x, y, rw, rh)) or x < 0 or y < 0
            or rw <= 0 or rh <= 0 or x + rw > 1 or y + rh > 1):
        raise ValueError('选框必须位于图像范围内。')
    x0, y0 = int(math.floor(x * width)), int(math.floor(y * height))
    x1, y1 = int(math.ceil((x + rw) * width)), int(math.ceil((y + rh) * height))
    if x1 - x0 < 5 or y1 - y0 < 5:
        raise ValueError('选框太小，请重新框选。')
    # GrabCut needs definite background. A border around the ROI also makes it
    # possible to notice when the selected object has been cut off by the box.
    if x0 < 1 or y0 < 1 or x1 > width - 1 or y1 > height - 1:
        raise ValueError('选框须与画面边缘留出间隔，才能估计背景。')
    labels = np.zeros((height, width), dtype=np.uint8)
    background = np.zeros((1, 65), dtype=np.float64)
    foreground = np.zeros((1, 65), dtype=np.float64)
    try:
        cv2.grabCut(np.ascontiguousarray(image_rgb), labels,
                    (x0, y0, x1 - x0, y1 - y0), background, foreground,
                    5, cv2.GC_INIT_WITH_RECT)
    except cv2.error as exc:
        raise ValueError('无法生成候选轮廓，请调整选框。') from exc
    mask = (labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)
    count = int(mask.sum())
    if count < max(4, int((x1-x0)*(y1-y0) * .003)):
        raise ValueError('未能分出足够的前景，请调整选框或更换画面。')
    rectangle = mask[y0:y1, x0:x1]
    edge_pixels = int(rectangle[0].sum() + rectangle[-1].sum()
                      + rectangle[1:-1, 0].sum() + rectangle[1:-1, -1].sum())
    foreground_fraction = count / ((x1-x0)*(y1-y0))
    warnings = []
    if edge_pixels:
        warnings.append('候选轮廓接触选框边缘，物体可能被截断。')
    if foreground_fraction > .9:
        warnings.append('候选轮廓几乎填满选框，可能包含背景。')
    overlay = image_rgb.copy()
    overlay[mask] = (overlay[mask].astype(np.float32) * .55
                     + np.array([40, 230, 90], dtype=np.float32) * .45).astype(np.uint8)
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(overlay, contours, -1, (255, 70, 50), 1)
    return mask, overlay, {'foregroundPixels': count, 'foregroundFractionOfBox': foreground_fraction,
                           'boxPixels': [x0, y0, x1-x0, y1-y0],
                           'boxEdgeForegroundPixels': edge_pixels, 'warnings': warnings}
