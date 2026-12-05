#!/usr/bin/env python3
"""Check two captured frames against their recorded camera poses; this does not test metric scale.

Requires Python with numpy and opencv-python, plus ffmpeg and ffprobe on PATH.
Example:
    python m3l_geometry_check.py /path/to/scan 20.005 22.007

Video pixels are decoded without applying the MP4 track transform. Metadata PTS
are compared to ffprobe presentation timestamps before extracting frames.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np


def run_json(args):
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True).stdout)


def fail(message):
    raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('scan_dir', type=Path)
    parser.add_argument('time1', type=float, help='first requested video time, seconds')
    parser.add_argument('time2', type=float, help='second requested video time, seconds')
    args = parser.parse_args()
    if args.time1 < 0 or args.time2 <= args.time1:
        parser.error('times must satisfy 0 <= time1 < time2')
    for executable in ('ffmpeg', 'ffprobe'):
        if not shutil.which(executable):
            fail(f'{executable} is required on PATH')
    metadata = json.loads((args.scan_dir / 'frame_metadata.json').read_text())
    if (metadata.get('schemaVersion'), metadata.get('imageCoordinates'), metadata.get('matrixLayout')) != (1, 'captured-image-pixels', 'row-major') or metadata.get('coordinateSystem') not in ('arkit-world-y-up-meters', 'arcore-world-y-up-meters'):
        fail('unsupported frame metadata format')
    frames = metadata['frames']
    if not frames:
        fail('no frames in metadata')
    if args.time1 < frames[0]['videoTime'] or args.time2 > frames[-1]['videoTime']:
        fail('requested times must fall within the recorded metadata time range')
    selected = [min(frames, key=lambda f: abs(f['videoTime'] - t)) for t in (args.time1, args.time2)]
    if selected[0]['videoTime'] == selected[1]['videoTime']:
        fail('requested times select the same frame')
    video = args.scan_dir / 'video.mp4'
    probe = run_json(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                      'stream=width,height:frame=best_effort_timestamp_time', '-of', 'json', str(video)])
    w, h = probe['streams'][0]['width'], probe['streams'][0]['height']
    decoded_pts = [float(f['best_effort_timestamp_time']) for f in probe['frames']]
    indices = [min(range(len(decoded_pts)), key=lambda i: abs(decoded_pts[i] - f['videoTime'])) for f in selected]
    delta = [abs(decoded_pts[i] - f['videoTime']) for i, f in zip(indices, selected)]
    if max(delta) > 0.002:
        fail(f'could not match metadata to decoded PTS within 2 ms: {delta}')
    if indices[0] >= indices[1]:
        fail('decoded video frames are not in the expected order')
    for frame in selected:
        if (frame['imageWidth'], frame['imageHeight']) != (w, h):
            fail('video dimensions do not match raw-image intrinsics')
    expression = f"select='eq(n,{indices[0]})+eq(n,{indices[1]})',format=gray"
    result = subprocess.run(['ffmpeg', '-v', 'error', '-noautorotate', '-i', str(video), '-vf', expression,
                             '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                            check=True, capture_output=True)
    pixels = np.frombuffer(result.stdout, dtype=np.uint8)
    if pixels.size != 2 * w * h:
        fail(f'expected two {w}x{h} decoded frames, received {pixels.size} bytes')
    images = pixels.reshape(2, h, w)
    # Resize for speed and apply the same scale to both camera matrices.
    scale = min(1.0, 1280 / w)
    size = (round(w * scale), round(h * scale))
    sx, sy = size[0] / w, size[1] / h
    images = [cv2.resize(img, size, interpolation=cv2.INTER_AREA) for img in images]
    sift = cv2.SIFT_create(nfeatures=4000)
    features = [sift.detectAndCompute(img, None) for img in images]
    if any(f[1] is None for f in features):
        fail('insufficient image features')
    pairs = cv2.BFMatcher().knnMatch(features[0][1], features[1][1], k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.7 * p[1].distance]
    if len(good) < 8:
        fail(f'only {len(good)} feature matches; at least 8 required')
    points = [np.array([features[j][0][getattr(m, 'queryIdx' if j == 0 else 'trainIdx')].pt for m in good]) for j in (0, 1)]
    _, mask = cv2.findFundamentalMat(points[0], points[1], cv2.FM_RANSAC, 1.5, 0.999)
    if mask is None:
        fail('visual RANSAC failed to estimate a fundamental matrix')
    inliers = mask.ravel().astype(bool)
    if inliers.sum() < 8:
        fail(f'only {inliers.sum()} RANSAC inliers')
    scale_matrix = np.diag([sx, sy, 1.0])
    K1, K2 = [scale_matrix @ np.asarray(f['intrinsics'], dtype=float) for f in selected]
    T1, T2 = [np.asarray(f['cameraToWorld'], dtype=float) for f in selected]
    # OpenCV looks along +Z with Y down. ARKit and ARCore cameras look along -Z with Y up.
    Q = np.diag([1.0, -1.0, -1.0])
    R = Q @ T2[:3, :3].T @ T1[:3, :3] @ Q
    t = Q @ T2[:3, :3].T @ (T1[:3, 3] - T2[:3, 3])
    baseline = float(np.linalg.norm(t))
    if baseline < 1e-5:
        fail('translation too small to evaluate epipolar geometry')
    tx = np.array([[0, -t[2], t[1]], [t[2], 0, -t[0]], [-t[1], t[0], 0]])
    F = np.linalg.inv(K2).T @ tx @ R @ np.linalg.inv(K1)
    homogeneous = [np.c_[p, np.ones(len(p))] for p in points]
    line2 = (F @ homogeneous[0].T).T
    line1 = (F.T @ homogeneous[1].T).T
    dot = np.abs(np.sum(homogeneous[1] * line2, axis=1))
    distance = dot * np.sqrt(1 / np.sum(line1[:, :2] ** 2, axis=1) + 1 / np.sum(line2[:, :2] ** 2, axis=1)) / np.sqrt(2)
    P1 = K1 @ np.c_[np.eye(3), np.zeros(3)]
    P2 = K2 @ np.c_[R, t]
    homogeneous_3d = cv2.triangulatePoints(P1, P2, points[0][inliers].T, points[1][inliers].T)
    xyz = homogeneous_3d[:3] / homogeneous_3d[3]
    positive = (xyz[2] > 0) & ((R @ xyz + t[:, None])[2] > 0)
    errors = distance[inliers]
    output = {
        'requestedSeconds': [args.time1, args.time2],
        'metadataSeconds': [f['videoTime'] for f in selected],
        'decodedPTSSeconds': [decoded_pts[i] for i in indices],
        'ptsDifferenceSeconds': delta,
        'trackingStates': [f['trackingState'] for f in selected],
        'baselineMetersReportedByARKit': baseline,
        'analysisImageSize': list(size),
        'descriptorMatches': len(good),
        'visualRansacInliers': int(inliers.sum()),
        'epipolarErrorPixelsMedian': float(np.median(errors)),
        'epipolarErrorPixelsP90': float(np.percentile(errors, 90)),
        'positiveDepthBothCameras': int(positive.sum()),
        'interpretation': 'Feature matches and independently estimated visual RANSAC inliers may contain outliers; two views do not establish global accuracy or validate metric scale. Epipolar geometry cannot validate translation scale.',
    }
    if any(f['trackingState'] != 'normal' for f in selected):
        output['warning'] = 'At least one selected frame has non-normal tracking.'
    if baseline < 0.01:
        output['baselineWarning'] = 'Baseline under 1 cm; epipolar and triangulation tests may be unstable.'
    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, json.JSONDecodeError, subprocess.CalledProcessError, cv2.error, np.linalg.LinAlgError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(1)
