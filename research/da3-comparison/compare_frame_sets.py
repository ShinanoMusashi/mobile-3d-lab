#!/usr/bin/env python3
"""Compare two pose-aligned DA3 frame sets without fitting or changing scale."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

import compare_resolutions as common
from m3l_backend.trajectory_diagnostic import _decode, _probe
from pointcloud_comparison import write_ply


FRAME_COLORS = np.array([[255, 100, 95], [91, 210, 130], [105, 160, 255],
                         [240, 190, 80], [200, 120, 240]], dtype=np.uint8)
COLOR_NAMES = ['red', 'green', 'blue', 'yellow', 'purple']


def assign_frame_colors(run_ids, frame_indices, all_ids):
    """Map local indices to one shared color per actual video frame ID."""
    if not run_ids or len(set(run_ids)) != len(run_ids) or len(set(all_ids)) != len(all_ids):
        raise ValueError('frame IDs must be nonempty and distinct')
    if len(all_ids) > len(FRAME_COLORS) or any(i not in all_ids for i in run_ids):
        raise ValueError('invalid shared frame IDs')
    indices = np.asarray(frame_indices)
    if (indices.ndim != 1 or not np.issubdtype(indices.dtype, np.integer)
            or (indices.size and (indices.min() < 0 or indices.max() >= len(run_ids)))):
        raise ValueError('invalid point frame indices')
    lookup = np.array([all_ids.index(i) for i in run_ids], dtype=np.uint8)
    return lookup[indices]


def render(path, clouds, labels, run_ids, all_ids, center, extent, mode):
    """Same projection, clipping, colors and plotting parameters as the resolution comparison."""
    fig, axes = plt.subplots(2, 2, figsize=(16, 11), facecolor='#101820')
    for row, (cloud, label, ids) in enumerate(zip(clouds, labels, run_ids)):
        xyz, rgb, frame = cloud
        colors = rgb if mode == 'rgb' else FRAME_COLORS[frame]
        inside = np.all(np.abs(xyz-center) <= extent/2, axis=1)
        for column, vertical in enumerate((1, 2)):
            axis = axes[row, column]; axis.set_facecolor('#101820')
            axis.scatter(xyz[inside, 0], xyz[inside, vertical], s=.12,
                         c=colors[inside]/255., linewidths=0, rasterized=True)
            axis.set_xlim(center[0]-extent/2, center[0]+extent/2)
            axis.set_ylim(center[vertical]-extent/2, center[vertical]+extent/2)
            axis.set_aspect('equal'); axis.grid(color='#53616a', alpha=.25)
            axis.tick_params(colors='#cbd5df'); axis.set_xlabel('world X (m)', color='#cbd5df')
            axis.set_ylabel('world '+('Y' if vertical == 1 else 'Z')+' (m)', color='#cbd5df')
            axis.set_title(f'{label} | frames {ids}\n'+('SIDE X/Y' if vertical == 1 else 'TOP X/Z')+
                           f' | {inside.sum():,} points in cube', color='white', loc='left', fontsize=10)
            for spine in axis.spines.values(): spine.set_color('#53616a')
    fig.suptitle('DA3 frame sets: same resolution, sensor poses and fixed world views', color='white', fontsize=14)
    legend = ', '.join(f'{idx} {COLOR_NAMES[i]}' for i, idx in enumerate(all_ids))
    fig.text(.5, .945, f'Common {extent:.2f} m 3D crop | pose-aligned; no extra registration or scale fitting',
             ha='center', color='#e8c177', fontsize=10)
    if mode == 'frames': fig.text(.5, .923, f'Frame colors: {legend}', ha='center', color='#cbd5df', fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, .89))
    fig.savefig(path, dpi=130, facecolor=fig.get_facecolor()); plt.close(fig)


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
    runs = [common.load_run(args.first_npz), common.load_run(args.second_npz)]
    if runs[0]['depth'].shape[1:] != runs[1]['depth'].shape[1:]:
        parser.error('runs must use the same output resolution')
    run_ids = [r['ids'] for r in runs]
    all_ids = sorted(set(run_ids[0]) | set(run_ids[1]))
    if len(all_ids) > len(FRAME_COLORS) or not set(run_ids[0]).intersection(run_ids[1]):
        parser.error('at most five frame IDs, with at least one shared frame, are required')
    metadata = json.loads((scan/'frame_metadata.json').read_text())
    keys = ('schemaVersion', 'coordinateSystem', 'imageCoordinates', 'matrixLayout')
    if tuple(metadata.get(k) for k in keys) != (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major'):
        raise ValueError('unsupported metadata coordinates')
    frames = metadata['frames']; width, height, timestamps = _probe(scan/'video.mp4')
    if len(timestamps) != len(frames): raise ValueError('video and metadata frame counts differ')
    for idx in all_ids:
        if idx >= len(frames): raise ValueError('frame index out of range')
        frame = frames[idx]
        if (frame['trackingState'] != 'normal' or (frame['imageWidth'], frame['imageHeight']) != (width, height)
                or not np.isfinite(timestamps[idx]) or not np.isfinite(frame['videoTime'])
                or abs(timestamps[idx]-frame['videoTime']) > .002):
            raise ValueError('video and frame metadata do not match')
    images = dict(zip(all_ids, _decode(scan/'video.mp4', all_ids, width, height)))
    raw_outputs = [common.build_cloud(run, frames, [images[i] for i in run['ids']], width, height) for run in runs]
    clouds = []
    for run, (cloud, _) in zip(runs, raw_outputs):
        points, rgb, local_frame = cloud
        clouds.append((points, rgb, assign_frame_colors(run['ids'], local_frame, all_ids)))
    labels = [f'{label} ({run["depth"].shape[2]}x{run["depth"].shape[1]}, {len(cloud[0]):,} total points)'
              for label, run, cloud in zip(args.labels, runs, clouds)]
    out.mkdir(parents=True, exist_ok=False)
    for i, cloud in enumerate(clouds): write_ply(out/f'run_{i+1}.ply', cloud[0], cloud[1])
    center = np.asarray(args.center)
    for name, extent in [('overview', args.overview_extent), ('closeup', args.closeup_extent)]:
        for mode in ('rgb', 'frames'):
            render(out/f'{name}_{mode}.png', clouds, labels, run_ids, all_ids, center, extent, mode)
    manifest = {'frameColorMapping': {str(idx): COLOR_NAMES[i] for i, idx in enumerate(all_ids)},
                'worldCropCenterMeters': args.center,
                'runs': [{'label': label, 'frameIndices': run['ids'], 'resolution': list(run['depth'].shape[1:]),
                          'validPointCount': len(cloud[0]), 'validPerFrame': output[1],
                          'rgbSource': 'processed_images' if run['processed'] is not None else 'raw frame resized with INTER_AREA'}
                         for label, run, cloud, output in zip(args.labels, runs, clouds, raw_outputs)],
                'limits': ['Each run uses its original number of frames and points; density is not quality.',
                           'Pose-aligned output scale is unvalidated, and adding views may change it.',
                           'Only finite depth in (0.05,20) m is retained.',
                           'No confidence filtering, ICP, extra scale fitting, segmentation, or mesh.',
                           'NPZ provenance cannot be inferred; inputs must come from the same video.',
                           'Orthographic views and cubic crops overdraw points.']}
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False)+'\n')
    print(json.dumps(manifest))


if __name__ == '__main__':
    main()
