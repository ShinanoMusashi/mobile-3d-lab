"""Experimental per-frame target point clouds and cross-view depth evidence.

A mask is an external estimate, not ground truth.  All geometry assumes DA3's
output is optical-axis Z depth and uses the same processed intrinsics and
ARKit camera-to-world pose as the unregistered reconstruction.  A supported
point is evidence of agreement, not a measurement of accuracy.
"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ObjectFrame:
    rgb: np.ndarray                 # H x W x 3, uint8, unrotated
    depth: np.ndarray               # H x W, optical-axis Z, metres (assumed)
    intrinsics: np.ndarray          # 3 x 3 at the depth resolution
    camera_to_world: np.ndarray     # 4 x 4 ARKit, row-major, y up
    mask: np.ndarray                # H x W bool, foreground estimate


@dataclass(frozen=True)
class ObjectCloud:
    points: np.ndarray              # N x 3, ARKit world coordinates
    colors: np.ndarray              # N x 3, uint8
    source_frame: np.ndarray        # N, index into input frames
    source_pixel: np.ndarray        # N x 2, x/y in processed image
    support_views: np.ndarray       # N, other-view counts
    conflict_views: np.ndarray      # N, other-view counts
    occluded_views: np.ndarray      # N, other-view counts
    unknown_views: np.ndarray       # N, other-view counts

    def categories(self):
        """Exclusive classes, including mixed evidence rather than hiding it."""
        supported = (self.support_views > 0) & (self.conflict_views == 0)
        conflict = (self.conflict_views > 0) & (self.support_views == 0)
        mixed = (self.support_views > 0) & (self.conflict_views > 0)
        unknown = (self.support_views == 0) & (self.conflict_views == 0)
        return {'supported': supported, 'conflict': conflict,
                'mixed': mixed, 'unknown': unknown}


def _validate(frame):
    rgb = np.asarray(frame.rgb)
    depth = np.asarray(frame.depth)
    mask = np.asarray(frame.mask)
    k = np.asarray(frame.intrinsics, dtype=np.float64)
    pose = np.asarray(frame.camera_to_world, dtype=np.float64)
    if (depth.ndim != 2 or min(depth.shape) < 2 or rgb.shape != (*depth.shape, 3)
            or rgb.dtype != np.uint8 or mask.shape != depth.shape or mask.dtype != np.bool_
            or not np.issubdtype(depth.dtype, np.number) or np.iscomplexobj(depth)):
        raise ValueError('RGB, depth or binary mask has invalid dimensions or type')
    if (k.shape != (3, 3) or not np.isfinite(k).all() or k[0, 0] <= 0 or k[1, 1] <= 0
            or not np.allclose(k[2], [0, 0, 1], atol=1e-6)):
        raise ValueError('invalid intrinsics')
    if (pose.shape != (4, 4) or not np.isfinite(pose).all()
            or not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-6)
            or not np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-3)
            or not np.isclose(np.linalg.det(pose[:3, :3]), 1, atol=1e-3)):
        raise ValueError('camera pose is not a rigid transform')
    return rgb, depth, mask, k, pose


def build_object_cloud(frames, *, min_depth=.05, max_depth=20., absolute_tolerance=.03,
                       relative_tolerance=.03):
    """Back-project each masked frame and compare to *other* masked views.

    Agreement is |z_expected-z_observed| <= max(absolute_tolerance,
    relative_tolerance*z_observed). A nearer projected point contradicts the
    observed surface; a farther projected point may be occluded and is unknown.
    No evidence is inferred outside the other mask/image or for invalid depth.
    Counts partition the other views; unknown_views includes occluded views.
    Pixels use nearest-neighbour sampling, so threshold results are approximate.
    No mask propagation, mesh construction, registration, or scale calibration
    is performed here.  The raw target cloud always remains available.
    """
    if not 2 <= len(frames) <= 5:
        raise ValueError('expected 2–5 object frames')
    numbers = (min_depth, max_depth, absolute_tolerance, relative_tolerance)
    if (not all(np.isfinite(x) for x in numbers) or not 0 < min_depth < max_depth
            or absolute_tolerance < 0 or relative_tolerance < 0):
        raise ValueError('invalid depth range or tolerance')
    checked = [_validate(frame) for frame in frames]
    point_sets, color_sets, source_sets, pixel_sets = [], [], [], []
    for i, (rgb, depth, mask, k, pose) in enumerate(checked):
        valid = mask & np.isfinite(depth) & (depth >= min_depth) & (depth <= max_depth)
        y, x = np.nonzero(valid)
        pixels = np.stack((x, y, np.ones_like(x)), axis=0)
        rays = np.linalg.solve(k, pixels)
        camera = rays * depth[y, x]
        camera[1:] *= -1
        world = pose[:3, :3] @ camera + pose[:3, 3:4]
        point_sets.append(world.T)
        color_sets.append(rgb[y, x])
        source_sets.append(np.full(len(x), i, dtype=np.uint8))
        pixel_sets.append(np.column_stack((x, y)).astype(np.int32))
    if not any(len(points) for points in point_sets):
        raise ValueError('no valid masked depth points')
    points = np.concatenate(point_sets).astype(np.float32)
    colors = np.concatenate(color_sets)
    source = np.concatenate(source_sets)
    pixels = np.concatenate(pixel_sets)
    n = len(points)
    support = np.zeros(n, dtype=np.uint8)
    conflict = np.zeros(n, dtype=np.uint8)
    occluded = np.zeros(n, dtype=np.uint8)
    unknown = np.zeros(n, dtype=np.uint8)
    # Convert coordinates to float64 before all inverse transforms and division.
    world = points.astype(np.float64)
    for j, (_, depth, mask, k, pose) in enumerate(checked):
        candidates = np.flatnonzero(source != j)
        camera_ar = (world[candidates] - pose[:3, 3]) @ pose[:3, :3]
        camera_cv = camera_ar * np.array([1., -1., -1.])
        z = camera_cv[:, 2]
        q = camera_cv @ k.T
        valid_z = np.isfinite(z) & (z >= min_depth) & (z <= max_depth)
        x = np.zeros(len(z), dtype=np.int64)
        y = np.zeros(len(z), dtype=np.int64)
        # Reject coordinates before integer conversion to avoid overflow.
        u = np.zeros_like(z); v = np.zeros_like(z)
        np.divide(q[:, 0], z, out=u, where=valid_z)
        np.divide(q[:, 1], z, out=v, where=valid_z)
        h, w = depth.shape
        inside = valid_z & np.isfinite(u) & np.isfinite(v) & (u >= -.5) & (u < w-.5) & (v >= -.5) & (v < h-.5)
        x[inside] = np.floor(u[inside]+.5).astype(np.int64)
        y[inside] = np.floor(v[inside]+.5).astype(np.int64)
        considered = np.flatnonzero(inside)
        target_z = depth[y[considered], x[considered]]
        comparable = (mask[y[considered], x[considered]] & np.isfinite(target_z)
                      & (target_z >= min_depth) & (target_z <= max_depth))
        considered = considered[comparable]
        target_z = target_z[comparable]
        tol = np.maximum(absolute_tolerance, relative_tolerance * target_z)
        delta = z[considered] - target_z
        agree = np.abs(delta) <= tol
        front = delta < -tol
        behind = delta > tol
        support[candidates[considered[agree]]] += 1
        conflict[candidates[considered[front]]] += 1
        occluded[candidates[considered[behind]]] += 1
        # All non-comparable projections, including occluded projections, are unknown.
        unknown[candidates] += 1
        unknown[candidates[considered[agree | front]]] -= 1
    return ObjectCloud(points, colors, source, pixels, support, conflict, occluded, unknown)
