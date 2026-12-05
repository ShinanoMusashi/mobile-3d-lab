#!/usr/bin/env python3
"""Check project() against Open3D SampleRedwoodRGBDImages reference RGB-D data.

Pass the extracted sample folder containing camera_primesense.json, trajectory.log,
color/ and depth/. No input data are modified. Output is a JSON report, not a
measurement of iPhone accuracy; see redwood-validation.md for assumptions.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

from build_point_cloud import project


def load_sample(root):
    intrinsics = json.loads((root / 'camera_primesense.json').read_text())
    width, height = intrinsics['width'], intrinsics['height']
    # Open3D stores intrinsic_matrix in column-major order.
    k = np.asarray(intrinsics['intrinsic_matrix'], dtype=np.float64).reshape(3, 3).T
    lines = (root / 'trajectory.log').read_text().splitlines()
    if len(lines) % 5:
        raise ValueError('trajectory.log must contain 5 lines per pose')
    poses = []
    for i in range(0, len(lines), 5):
        pose = np.array([[float(v) for v in line.split()] for line in lines[i+1:i+5]])
        if pose.shape != (4, 4) or not np.isfinite(pose).all():
            raise ValueError('invalid pose matrix')
        poses.append(pose)
    depths, colors = [], []
    for i in range(len(poses)):
        depth = cv2.imread(str(root / 'depth' / f'{i:05}.png'), cv2.IMREAD_UNCHANGED)
        color = cv2.imread(str(root / 'color' / f'{i:05}.jpg'), cv2.IMREAD_COLOR)
        if depth is None or color is None or depth.shape != (height, width) or color.shape[:2] != (height, width):
            raise ValueError(f'missing or invalid RGB-D image for frame {i}')
        if depth.dtype != np.uint16:
            raise ValueError('expected unsigned 16-bit depth in millimetres')
        depths.append(depth.astype(np.float64) / 1000.0)
        colors.append(cv2.cvtColor(color, cv2.COLOR_BGR2RGB))
    return k, poses, depths, colors, width, height


def compare(source, target, k, poses, depths, colors, width, height, pose_mode):
    # Redwood is CV camera coordinates x-right/y-down/z-forward. project() expects
    # AR camera coordinates x-right/y-up/z-back; this conversion preserves world.
    cv_to_ar = np.diag([1.0, -1.0, -1.0, 1.0])
    if pose_mode == 'correct':
        pose = poses[source] @ cv_to_ar
    elif pose_mode == 'wrong_axes':
        pose = poses[source]
    elif pose_mode == 'wrong_pose_direction':
        pose = np.linalg.inv(poses[source]) @ cv_to_ar
    else:
        raise ValueError('unsupported pose mode')
    world, _, _ = project(colors[source], depths[source], k, pose, 2, .05, 3.0)
    homogeneous = np.column_stack((world, np.ones(len(world))))
    target_points = (np.linalg.inv(poses[target]) @ homogeneous.T).T[:, :3]
    target_points = target_points[target_points[:, 2] > 0]
    if not len(target_points):
        return {'validCount': 0}
    pixels = (k @ target_points.T).T
    uv = np.rint(pixels[:, :2] / pixels[:, 2, None]).astype(int)
    z = target_points[:, 2]
    in_view = ((uv[:, 0] >= 0) & (uv[:, 0] < width) & (uv[:, 1] >= 0)
               & (uv[:, 1] < height) & (z < 3.0))
    uv, z = uv[in_view], z[in_view]
    ref = depths[target][uv[:, 1], uv[:, 0]]
    valid = (ref > .05) & (ref < 3.0)
    error = np.abs(ref[valid] - z[valid])
    if not len(error):
        return {'validCount': 0}
    return {
        'validCount': len(error),
        'absoluteZResidualMedianMeters': float(np.median(error)),
        'absoluteZResidualP90Meters': float(np.percentile(error, 90)),
        'fractionWithin5cm': float(np.mean(error < .05)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample_dir', type=Path)
    args = parser.parse_args()
    k, poses, depths, colors, width, height = load_sample(args.sample_dir)
    if len(poses) < 5:
        raise ValueError('expected the five-frame Open3D Redwood sample')
    report = {
        'source': 'Open3D SampleRedwoodRGBDImages living-room1 sample',
        'stridePixels': 2,
        'depthRangeMeters': [0.05, 3.0],
        'method': 'nearest-pixel target axial-depth residual after projection; valid overlapping depth only',
        'limitations': 'Sample trajectory and depth are not iPhone ground truth. Occlusions and missing depth are not specially handled; low residual does not prove absolute accuracy, RGB orientation or physical timestamp synchronization.',
        'pairs': [],
    }
    for source, target in ((0, 1), (0, 4)):
        result = {'sourceFrame': source, 'targetFrame': target,
                  'baselineMeters': float(np.linalg.norm(poses[source][:3, 3] - poses[target][:3, 3]))}
        for mode in ('correct', 'wrong_axes', 'wrong_pose_direction'):
            result[mode] = compare(source, target, k, poses, depths, colors, width, height, mode)
        report['pairs'].append(result)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, IndexError, np.linalg.LinAlgError, cv2.error) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(1)
