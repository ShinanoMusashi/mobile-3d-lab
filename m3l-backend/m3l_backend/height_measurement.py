"""Manual, auditable DA3 cap-to-support height proxy.

This estimates the separation of two *selected image patches* along ARKit
world Y (gravity up), assuming optical-axis Z depth.  It neither detects the
physical bottle endpoints nor proves metric accuracy.  In particular, a nearby
support patch represents the base only if it is genuinely on the same support
plane as the bottle.  The known actual height is never used as an input.
"""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class HeightFrame:
    frame_index: int
    depth: np.ndarray
    intrinsics: np.ndarray
    camera_to_world: np.ndarray
    top_rect: tuple[float, float, float, float]
    support_rect: tuple[float, float, float, float]


def _validate_geometry(frame):
    if type(frame.frame_index) is not int or frame.frame_index < 0:
        raise ValueError('帧编号无效')
    depth = np.asarray(frame.depth)
    k = np.asarray(frame.intrinsics, dtype=np.float64)
    pose = np.asarray(frame.camera_to_world, dtype=np.float64)
    if (depth.ndim != 2 or min(depth.shape) < 3 or depth.size > 504 * 504
            or not np.issubdtype(depth.dtype, np.number) or np.iscomplexobj(depth)):
        raise ValueError('深度图尺寸或类型无效')
    if (k.shape != (3, 3) or not np.isfinite(k).all() or k[0, 0] <= 0 or k[1, 1] <= 0
            or not np.allclose(k[2], [0, 0, 1], atol=1e-6)
            or abs(float(np.linalg.det(k))) < 1e-8):
        raise ValueError('相机内参无效')
    if (pose.shape != (4, 4) or not np.isfinite(pose).all()
            or not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-6)
            or not np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-3)
            or not np.isclose(np.linalg.det(pose[:3, :3]), 1, atol=1e-3)):
        raise ValueError('相机位姿不是有效刚体变换')
    return depth, k, pose


def _bounds(rect, width, height):
    try:
        if len(rect) != 4 or any(isinstance(v, (bool, np.bool_)) for v in rect):
            raise ValueError
        x, y, w, h = (float(v) for v in rect)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('选区须包含四个归一化数值') from None
    if (not all(math.isfinite(v) for v in (x, y, w, h)) or x < 0 or y < 0
            or w <= 0 or h <= 0 or x + w > 1 or y + h > 1):
        raise ValueError('选区须位于画面内')
    x0, y0 = int(math.floor(x * width)), int(math.floor(y * height))
    x1, y1 = int(math.ceil((x + w) * width)), int(math.ceil((y + h) * height))
    if x1-x0 < 3 or y1-y0 < 3:
        raise ValueError('选区太小，深度图上至少需要 3×3 像素')
    return x0, y0, x1, y1


def _patch(depth, inverse_k, pose, bounds):
    x0, y0, x1, y1 = bounds
    ys, xs = np.mgrid[y0:y1, x0:x1]
    z = depth[y0:y1, x0:x1]
    valid = np.isfinite(z) & (z >= .05) & (z <= 20.)
    count = int(valid.sum())
    total = int(valid.size)
    if count < 9 or count / total < .6:
        raise ValueError('选区的有效深度不足：至少需要 9 个有效像素且覆盖 60%')
    pixels = np.stack((xs[valid], ys[valid], np.ones(count)), axis=0)
    rays = inverse_k @ pixels
    camera = rays * z[valid]
    camera[1:] *= -1
    world_y = (pose[1, :3] @ camera) + pose[1, 3]
    q10, median, q90 = np.percentile(world_y, [10, 50, 90])
    return {'worldYMedianMeters': float(median), 'worldYPercentile10Meters': float(q10),
            'worldYPercentile90Meters': float(q90), 'validPixels': count, 'totalPixels': total,
            'validFraction': count / total, 'boundsProcessedPixels': [x0, y0, x1-x0, y1-y0]}


def measure_height(frames):
    """Measure selected patches independently in 1–5 DA3 frames.

    The primary value is the difference of the median world-Y coordinates of
    top and support patches. Percentile ranges describe variation *within the
    selected pixels*, not a confidence interval or ground-truth accuracy.
    Frame median/range characterize only these correlated model predictions.
    """
    if not 1 <= len(frames) <= 5:
        raise ValueError('请提供 1–5 帧')
    indices = [frame.frame_index for frame in frames]
    if len(set(indices)) != len(indices):
        raise ValueError('帧编号不能重复')
    results = []
    for frame in frames:
        depth, k, pose = _validate_geometry(frame)
        height, width = depth.shape
        top_bounds = _bounds(frame.top_rect, width, height)
        support_bounds = _bounds(frame.support_rect, width, height)
        # The same pixel cannot represent both selected surfaces.
        if (max(top_bounds[0], support_bounds[0]) < min(top_bounds[2], support_bounds[2])
                and max(top_bounds[1], support_bounds[1]) < min(top_bounds[3], support_bounds[3])):
            raise ValueError('瓶盖和支撑面选区不能重叠')
        inv_k = np.linalg.inv(k)
        top = _patch(depth, inv_k, pose, top_bounds)
        support = _patch(depth, inv_k, pose, support_bounds)
        difference = top['worldYMedianMeters'] - support['worldYMedianMeters']
        results.append({'frameIndex': frame.frame_index, 'top': top, 'support': support,
                        'heightProxyMeters': float(difference),
                        'warning': '顶部低于支撑面，请检查选区和坐标。' if difference <= 0 else None})
    values = np.asarray([entry['heightProxyMeters'] for entry in results])
    return {'frames': results, 'frameMedianMeters': float(np.median(values)),
            'frameMinimumMeters': float(np.min(values)), 'frameMaximumMeters': float(np.max(values)),
            'method': 'median world-Y(top patch) minus median world-Y(support patch)',
            'limitations': '深度、位姿和尺度未经验证；选区必须分别位于瓶盖顶部和与瓶底同高的支撑面。'
                           '图像未见瓶底时这是高度近似，不是瓶底测量。各帧来自同一模型预测，彼此相关；'
                           '区域分位数及帧间范围不是准确度或置信区间。'}
