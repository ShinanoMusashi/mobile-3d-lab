#!/usr/bin/env python3
"""Offline fixed-world comparison of two DA3 runs; never changes scan inputs."""
import argparse
import json
from pathlib import Path

import cv2
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from m3l_backend.trajectory_diagnostic import _decode, _probe
from pointcloud_comparison import world_points, write_ply


def load_run(path):
    """Read only standard numerical arrays; do not unpickle arbitrary objects."""
    with np.load(path, allow_pickle=False) as data:
        required = ('depth', 'intrinsics', 'extrinsics', 'frame_indices')
        if any(key not in data for key in required):
            raise ValueError(f'{path}: incomplete DA3 NPZ')
        depth = np.array(data['depth'])
        K = np.array(data['intrinsics'])
        E = np.array(data['extrinsics'])
        ids = np.array(data['frame_indices'])
        processed = np.array(data['processed_images']) if 'processed_images' in data else None
    if (depth.ndim != 3 or not 1 <= len(depth) <= 5 or min(depth.shape[1:]) < 2
            or ids.shape != (len(depth),) or not np.issubdtype(ids.dtype, np.integer)
            or K.shape != (len(depth), 3, 3) or E.shape != (len(depth), 3, 4)
            or not np.isfinite(K).all() or not np.isfinite(E).all()):
        raise ValueError(f'{path}: invalid depth or camera arrays')
    if processed is not None and (processed.shape != (*depth.shape, 3) or processed.dtype != np.uint8):
        raise ValueError(f'{path}: invalid processed RGB images')
    values = ids.tolist()
    if values != sorted(set(values)) or min(values) < 0:
        raise ValueError(f'{path}: frame IDs must be ordered and distinct')
    return {'depth': depth, 'K': K, 'E': E, 'ids': values, 'processed': processed}


def expected_camera(frame, input_width, input_height, output_width, output_height):
    """ARKit camera-to-world -> OpenCV world-to-camera, and resized K."""
    T = np.asarray(frame['cameraToWorld'], dtype=float)
    K = np.asarray(frame['intrinsics'], dtype=float)
    if T.shape != (4, 4) or K.shape != (3, 3) or not np.isfinite(T).all() or not np.isfinite(K).all():
        raise ValueError('invalid camera metadata')
    R = T[:3, :3]
    if (not np.allclose(T[3], [0, 0, 0, 1], atol=1e-5)
            or not np.allclose(R.T @ R, np.eye(3), atol=1e-3)
            or not np.isclose(np.linalg.det(R), 1, atol=1e-3)
            or K[0, 0] <= 0 or K[1, 1] <= 0):
        raise ValueError('invalid camera pose or intrinsic matrix')
    Q = np.diag([1., -1., -1.])
    E = np.column_stack((Q @ R.T, -Q @ R.T @ T[:3, 3]))
    return np.diag([output_width / input_width, output_height / input_height, 1.]) @ K, E


def build_cloud(run, frames, images, width, height):
    H, W = run['depth'].shape[1:]
    points, rgbs, frame_ids, counts = [], [], [], []
    for j, frame_index in enumerate(run['ids']):
        frame = frames[frame_index]
        expected_k, expected_e = expected_camera(frame, width, height, W, H)
        if (not np.allclose(expected_k, run['K'][j], atol=1., rtol=.001)
                or not np.allclose(expected_e, run['E'][j], atol=1e-3, rtol=1e-3)):
            raise ValueError('output camera differs from metadata or uses an unsupported crop')
        depth = run['depth'][j]
        valid = np.isfinite(depth.ravel()) & (depth.ravel() > .05) & (depth.ravel() < 20.)
        if run['processed'] is None:
            rgb = cv2.cvtColor(cv2.resize(images[j], (W, H), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        else:
            rgb = run['processed'][j]
        world = world_points(depth, run['K'][j], run['E'][j])
        points.append(world[valid]); rgbs.append(rgb.reshape(-1, 3)[valid])
        frame_ids.append(np.full(valid.sum(), j, dtype=np.uint8)); counts.append(int(valid.sum()))
    return (np.concatenate(points), np.concatenate(rgbs), np.concatenate(frame_ids)), counts


def figure(path, clouds, labels, frame_indices, center, extent, color_mode):
    fig, axes = plt.subplots(2, 2, figsize=(16, 11), facecolor='#101820')
    frame_colors = np.array([[255, 100, 95], [91, 210, 130], [105, 160, 255], [240, 190, 80], [200, 120, 240]], dtype=np.uint8)
    for row, (cloud, label) in enumerate(zip(clouds, labels)):
        xyz, rgb, frames = cloud
        color = rgb if color_mode == 'rgb' else frame_colors[frames]
        mask = np.all(np.abs(xyz-center) <= extent/2, axis=1)
        for col, vertical in enumerate((1, 2)):
            axis = axes[row, col]; axis.set_facecolor('#101820')
            axis.scatter(xyz[mask, 0], xyz[mask, vertical], s=.12, c=color[mask]/255., linewidths=0, rasterized=True)
            axis.set_xlim(center[0]-extent/2, center[0]+extent/2)
            axis.set_ylim(center[vertical]-extent/2, center[vertical]+extent/2)
            axis.set_aspect('equal'); axis.grid(color='#53616a', alpha=.25)
            axis.tick_params(colors='#cbd5df'); axis.set_xlabel('world X (m)', color='#cbd5df')
            axis.set_ylabel('world ' + ('Y' if vertical == 1 else 'Z') + ' (m)', color='#cbd5df')
            axis.set_title(f'{label}  '+('SIDE X/Y' if vertical == 1 else 'TOP X/Z')+f'  ({mask.sum():,} points shown)', color='white', loc='left')
            for spine in axis.spines.values(): spine.set_color('#53616a')
    title = 'DA3 resolutions: same frames, sensor poses, fixed world views'
    if color_mode == 'frames':
        title += ' | Frame colors in input order: red / green / blue / yellow / purple'
    fig.suptitle(title, color='white', fontsize=14)
    fig.text(.5, .94, f'Frames {frame_indices} | common {extent:.2f} m 3D crop | different sample densities | pose-aligned, no registration', ha='center', color='#e8c177', fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, .92)); fig.savefig(path, dpi=130, facecolor=fig.get_facecolor()); plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-dir', type=Path, required=True)
    parser.add_argument('--first-npz', type=Path, required=True)
    parser.add_argument('--second-npz', type=Path, required=True)
    parser.add_argument('--labels', nargs=2, default=['DA3 first', 'DA3 second'])
    parser.add_argument('--center', nargs=3, type=float, required=True)
    parser.add_argument('--overview-extent', type=float, default=2.7)
    parser.add_argument('--closeup-extent', type=float, default=.8)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    scan, out = args.scan_dir.resolve(), args.out.resolve()
    if (out.exists() or out == scan or scan in out.parents or not np.isfinite(args.center).all()
            or not all(np.isfinite(x) and 0 < x <= 100 for x in (args.overview_extent, args.closeup_extent))):
        parser.error('output must be new and outside scan; center and extents must be finite')
    runs = [load_run(args.first_npz), load_run(args.second_npz)]
    if runs[0]['ids'] != runs[1]['ids']:
        parser.error('DA3 runs must use identical ordered frame IDs')
    metadata = json.loads((scan/'frame_metadata.json').read_text())
    keys = ('schemaVersion', 'coordinateSystem', 'imageCoordinates', 'matrixLayout')
    if tuple(metadata.get(k) for k in keys) != (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major'):
        raise ValueError('unsupported metadata coordinates')
    frames = metadata['frames']; width, height, timestamps = _probe(scan/'video.mp4')
    if len(timestamps) != len(frames): raise ValueError('video and metadata frame counts differ')
    ids = runs[0]['ids']
    for idx in ids:
        if idx >= len(frames): raise ValueError('frame index out of range')
        f = frames[idx]
        if (f['trackingState'] != 'normal' or (f['imageWidth'], f['imageHeight']) != (width, height)
                or not np.isfinite(timestamps[idx]) or not np.isfinite(f['videoTime'])
                or abs(timestamps[idx] - f['videoTime']) > .002):
            raise ValueError('video and frame metadata do not match')
    images = _decode(scan/'video.mp4', ids, width, height)
    outputs = [build_cloud(run, frames, images, width, height) for run in runs]
    clouds = [x[0] for x in outputs]; center = np.asarray(args.center)
    out.mkdir(parents=True, exist_ok=False)
    for index, cloud in enumerate(clouds): write_ply(out/f'run_{index+1}.ply', cloud[0], cloud[1])
    labels = [f'{label} ({run["depth"].shape[2]}x{run["depth"].shape[1]}, {len(cloud[0]):,} points)'
              for label, run, cloud in zip(args.labels, runs, clouds)]
    for label, extent in [('overview', args.overview_extent), ('closeup', args.closeup_extent)]:
        for mode in ('rgb', 'frames'):
            figure(out/f'{label}_{mode}.png', clouds, labels, ids, center, extent, mode)
    manifest = {'frameIndices': ids, 'worldCropCenterMeters': args.center,
                'runs': [{'label': label, 'resolution': list(run['depth'].shape[1:]),
                          'validPointCount': len(cloud[0]), 'validPerFrame': output[1],
                          'rgbSource': 'processed_images' if run['processed'] is not None else 'raw frame resized with INTER_AREA'}
                         for label, run, cloud, output in zip(args.labels, runs, clouds, outputs)],
                'limits': ['Different sampling densities: plot density is not a quality measure.',
                           'Both depths were aligned to the same input poses; metric accuracy is unverified.',
                           'Only valid finite depths in (0.05,20) m are retained.',
                           'No confidence filtering, ICP, post-hoc scale fitting, segmentation, or mesh.',
                           'NPZ provenance cannot be inferred; inputs must be genuine runs on the same video.',
                           'Orthographic views and cubic crops overdraw points.']}
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False)+'\n')
    print(json.dumps(manifest))


if __name__ == '__main__':
    main()
