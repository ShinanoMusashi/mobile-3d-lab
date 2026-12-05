#!/usr/bin/env python3
"""Measure agreement of adjacent frames in an existing reconstruction.

No output or input files are modified.  By default, only raw estimated depth
is evaluated; --scale compares an explicitly supplied experimental scale.  The
result measures agreement of selected matches, not true geometric accuracy.
"""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

import cv2
import numpy as np

import calibrate_depth as cal


def validate_scale(value):
    scale = float(value)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('Experimental scale must be finite and greater than zero')
    return scale


def resolve_depth(result_dir, frame):
    relative = frame.get('depthFile')
    if not isinstance(relative, str) or not relative:
        raise ValueError('Result manifest is missing a depth file path')
    root = result_dir.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Depth file is missing or outside the result directory')
    expected = f"depth_{frame['videoTime']:.6f}.npy"
    if path.name != expected:
        raise ValueError('Depth file name does not match its video time')
    return path


def pair_metrics(pair, width, height, scale=None):
    mask = pair['mask']
    n = int(np.count_nonzero(mask))
    result = {
        'visualRansacInliers': pair['visualInlierCount'],
        'validMatches': n,
        'baselineMetersReportedByARKit': pair['baseline'],
    }
    if n < cal.MIN_MATCHES:
        result['gateResult'] = 'insufficient_matches'
        result['reason'] = f'Only {n} matches passed geometry and depth gates; at least {cal.MIN_MATCHES} are required.'
        return result
    errors = cal.errors(pair, 1.0)
    xy = pair['xy1'][mask] / [width, height]
    result.update({
        'gateResult': 'minimum_match_count_passed',
        'epipolarPixelsMedianP90': cal.quantile(pair['epipolar'][mask]),
        'triangulationAngleDegreesMedianP90': cal.quantile(pair['angles'][mask]),
        'rawDistanceMetersMedianP90': cal.quantile(errors),
        'sourceImageCoverageP10P90': np.quantile(xy, [.1, .9], axis=0).tolist(),
    })
    if scale is not None:
        result['experimentalDistanceMetersMedianP90'] = cal.quantile(cal.errors(pair, scale))
    quadrants = []
    for yi in range(2):
        for xi in range(2):
            selected = mask & (pair['xy1'][:, 0] >= xi * width / 2) & (pair['xy1'][:, 0] < (xi + 1) * width / 2) & (pair['xy1'][:, 1] >= yi * height / 2) & (pair['xy1'][:, 1] < (yi + 1) * height / 2)
            part = {**pair, 'mask': selected}
            count = int(np.count_nonzero(selected))
            item = {'rawImageQuadrantXY': [xi, yi], 'validMatches': count}
            if count >= 5:
                item['rawDistanceMetersMedianP90'] = cal.quantile(cal.errors(part, 1.0))
                if scale is not None:
                    item['experimentalDistanceMetersMedianP90'] = cal.quantile(cal.errors(part, scale))
            quadrants.append(item)
    result['quadrants'] = quadrants
    result['coverageWarning'] = 'Feature gates do not prove wide scene coverage; inspect quadrant counts and the images.'
    return result


def diagnose(scan, result_dir, scale=None):
    if scale is not None:
        scale = validate_scale(scale)
    for executable in ('ffmpeg', 'ffprobe'):
        if not shutil.which(executable):
            raise ValueError(f'{executable} is required')
    metadata = json.loads((scan / 'frame_metadata.json').read_text(encoding='utf-8'))
    expected = (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major')
    if tuple(metadata.get(k) for k in ('schemaVersion', 'coordinateSystem', 'imageCoordinates', 'matrixLayout')) != expected:
        raise ValueError('Unsupported frame metadata format')
    recorded = metadata['frames']
    manifest = json.loads((result_dir / 'manifest.json').read_text(encoding='utf-8'))
    requested = manifest['frameResults']
    if not 2 <= len(requested) <= 5:
        raise ValueError('Expected two to five reconstructed frames')
    times = [float(frame['videoTime']) for frame in requested]
    if any(not math.isfinite(t) for t in times) or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('Result frame times must be finite and strictly increasing')
    indices = [min(enumerate(recorded), key=lambda x: abs(x[1]['videoTime'] - t)) for t in times]
    if any(abs(frame['videoTime'] - t) > 1e-5 or frame['trackingState'] != 'normal' for (_, frame), t in zip(indices, times)):
        raise ValueError('A result frame does not match normal tracking metadata')
    if any(b[0] <= a[0] for a, b in zip(indices, indices[1:])):
        raise ValueError('Result frames must refer to distinct ordered metadata frames')
    depth_paths = [resolve_depth(result_dir, frame) for frame in requested]
    roots = list(dict.fromkeys(path.parent for path in depth_paths))
    video = scan / 'video.mp4'
    info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:frame=best_effort_timestamp_time', '-of', 'json', str(video)]))
    width, height = info['streams'][0]['width'], info['streams'][0]['height']
    pts = [float(frame['best_effort_timestamp_time']) for frame in info['frames']]
    if len(pts) != len(recorded) or any(not math.isfinite(pts[i]) or abs(pts[i] - f['videoTime']) > cal.PTS_TOLERANCE_S or (f['imageWidth'], f['imageHeight']) != (width, height) for i, f in indices):
        raise ValueError('Video frame count, PTS or image dimensions do not match metadata')
    new_width = min(width, 1280)
    new_height = round(height * new_width / width)
    expression = 'select=' + '+'.join(f'eq(n\\,{i})' for i, _ in indices) + f',scale={new_width}:{new_height},format=gray'
    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-noautorotate', '-i', str(video), '-vf', expression, '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
    if len(raw) != len(indices) * new_width * new_height:
        raise ValueError('Failed to decode expected video frames')
    images = np.frombuffer(raw, np.uint8).reshape(len(indices), new_height, new_width)
    cv2.setRNGSeed(0)
    sift = cv2.SIFT_create(nfeatures=5000)
    features = [sift.detectAndCompute(image, None) for image in images]
    report = {
        'method': 'adjacent frame-pair SIFT matches filtered by visual and ARKit geometry',
        'analysisImageWidthHeight': [new_width, new_height],
        'experimentalScale': scale,
        'thresholds': {'siftRatio': cal.RATIO, 'ransacPixels': cal.RANSAC_PX,
                       'arkitEpipolarPixels': cal.EPIPOLAR_PX, 'triangulationReprojectionPixels': cal.REPROJECTION_PX,
                       'minimumTriangulationAngleDegrees': cal.MIN_ANGLE_DEG, 'minimumBaselineMeters': .01,
                       'minimumFilteredMatches': cal.MIN_MATCHES},
        'pairs': [],
        'limitations': [
            'Estimated pose and model depth have no independent ground truth.',
            'Matching timestamps and depth filenames cannot prove the depth maps originated from this video; verify provenance.',
            'Filtered features can cluster on a single object and exclude difficult areas.',
            'Matching agreement is not a measure of room accuracy and does not validate metric scale.',
            'Adjacent pairs share frames and may share physical points; they are not independent samples.',
            'Experimental scale is not fitted by this tool and is never applied to output or input files.',
        ],
    }
    # Reuse the geometry and depth filters without excluding either sensor half.
    old_x_max = cal.TRAIN_X_MAX
    cal.TRAIN_X_MAX = 1.1
    try:
        for i in range(len(indices) - 1):
            frame1, frame2 = indices[i][1], indices[i + 1][1]
            item = {'videoTimesSeconds': [frame1['videoTime'], frame2['videoTime']]}
            try:
                pair = cal.match_pair(features[i], features[i + 1], frame1, frame2, (new_width, new_height), (height, width))
                pair = cal.data_pair(pair, frame1, frame2, roots, (height, width), 'left')
                item.update(pair_metrics(pair, new_width, new_height, scale))
            except (ValueError, np.linalg.LinAlgError, cv2.error) as error:
                item.update({'gateResult': 'unavailable', 'reason': str(error)})
            report['pairs'].append(item)
    finally:
        cal.TRAIN_X_MAX = old_x_max
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scan_dir', type=Path)
    parser.add_argument('result_dir', type=Path, help='existing reconstruction-result directory')
    parser.add_argument('--scale', type=validate_scale, default=None, help='optional experimental scale for comparison; never applied')
    args = parser.parse_args()
    try:
        print(json.dumps(diagnose(args.scan_dir, args.result_dir, args.scale), indent=2, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, KeyError, IndexError, json.JSONDecodeError, subprocess.CalledProcessError, cv2.error, np.linalg.LinAlgError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
