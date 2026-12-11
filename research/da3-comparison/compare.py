#!/usr/bin/env python3
"""Offline DA2/DA3 local depth comparison; writes new research outputs only."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'local-depth-evidence'))
import trajectory_calibration as calibration
from depth_anything_3.api import DepthAnything3
from m3l_backend.trajectory_diagnostic import _decode, _probe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-dir', required=True, type=Path)
    parser.add_argument('--summary', required=True, type=Path, help='ROI trajectory diagnostic JSON')
    parser.add_argument('--da2-depth', required=True, type=Path, help='raw-orientation axial NPY for summary start frame')
    parser.add_argument('--weights', required=True, type=Path, help='local DA3-SMALL model directory')
    parser.add_argument('--indices', nargs='+', required=True, type=int)
    parser.add_argument('--resolution', type=int, default=280)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    scan, out = args.scan_dir.resolve(), args.output_dir.resolve()
    if out.exists() or out == scan or scan in out.parents:
        parser.error('output must be a new directory outside the scan')
    summary = json.loads(args.summary.read_text())
    metadata = json.loads((scan / 'frame_metadata.json').read_text())
    frames = metadata['frames']
    ids = args.indices
    if len(ids) < 3 or len(ids) > 5 or ids != sorted(set(ids)) or summary['startFrame'] not in ids:
        parser.error('provide 3–5 distinct ordered frames including the diagnostic start frame')
    if set(ids).intersection(summary['extraFrameIndices']):
        parser.error('extra validation views cannot also be DA3 input frames')
    if not 56 <= args.resolution <= 504:
        parser.error('resolution must be 56–504')
    w, h, ts = _probe(scan / 'video.mp4')
    for i in ids:
        if i < 0 or i >= len(frames): parser.error('frame out of range')
        frame = frames[i]
        if frame['trackingState'] != 'normal' or abs(ts[i] - frame['videoTime']) > 0.002 or (frame['imageWidth'], frame['imageHeight']) != (w, h):
            parser.error('invalid frame metadata or timestamp mismatch')
        calibration.camera(frame)
    expected = (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major')
    if tuple(metadata.get(k) for k in ('schemaVersion','coordinateSystem','imageCoordinates','matrixLayout')) != expected:
        parser.error('unsupported coordinate system')
    raw = np.load(args.da2_depth, allow_pickle=False)
    if raw.shape != (h, w) or raw.ndim != 2:
        parser.error('DA2 depth must match raw sensor dimensions')
    images = [cv2.cvtColor(im, cv2.COLOR_BGR2RGB) for im in _decode(scan / 'video.mp4', ids, w, h)]
    Q = np.diag([1., -1., -1.]); ex = []; intr = []
    for i in ids:
        f = frames[i]; T = np.asarray(f['cameraToWorld']); E = np.eye(4)
        E[:3, :3] = Q @ T[:3, :3].T; E[:3, 3] = -E[:3, :3] @ T[:3, 3]
        ex.append(E); intr.append(f['intrinsics'])
    model = DepthAnything3.from_pretrained(str(args.weights)).to('cpu').eval()
    start = time.monotonic()
    prediction = model.inference(images, extrinsics=np.asarray(ex), intrinsics=np.asarray(intr), process_res=args.resolution, process_res_method='upper_bound_resize')
    duration = time.monotonic() - start
    d = prediction.depth[ids.index(summary['startFrame'])]
    if d.ndim != 2 or not np.isfinite(d).all() or np.any(d <= 0):
        raise ValueError('DA3 produced invalid depth')
    # Refuse unaccounted crop, rotation or shifts instead of resampling wrongly.
    k = np.array(intr[ids.index(summary['startFrame'])], dtype=float)
    expected_k = np.diag([d.shape[1]/w, d.shape[0]/h, 1.]) @ k
    actual_k = prediction.intrinsics[ids.index(summary['startFrame'])]
    if not np.allclose(expected_k, actual_k, rtol=1e-3, atol=1.):
        raise ValueError('DA3 preprocessing changed crop or intrinsics; geometry requires review')
    da3 = cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)
    reports = {}
    for name, depth in [('DA2', raw), ('DA3', da3)]:
        def sample(x, y):
            value = float(depth[int(round(y)), int(round(x))])
            return value if np.isfinite(value) and value > 0 else None
        reports[name] = calibration.evaluate(summary, metadata, depth.shape, sample)
    out.mkdir(parents=True, exist_ok=False)
    np.savez_compressed(out / 'da3-depth.npz', depth=prediction.depth, confidence=prediction.conf, intrinsics=prediction.intrinsics, extrinsics=prediction.extrinsics, frame_indices=np.asarray(ids))
    report = {'inputs': {'frameIndices': ids, 'diagnosticStart': summary['startFrame'], 'resolution': args.resolution, 'modelOutputShape': list(prediction.depth.shape)}, 'inferenceSeconds': duration, 'comparisons': reports, 'limits': ['DA2 depth file and frame provenance require independent verification.', 'DA3 and DA2 use different models, inputs, and resolution.', 'Same-video tracking and phone poses are not ground truth.', 'ROI rectangles may include background, reflections and occlusion.', 'Output depth convention and camera conversion require independent verification.', 'No correction is applied to any point cloud.']}
    (out / 'comparison.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    print(json.dumps({'output': str(out), 'inferenceSeconds': duration, 'comparisons': reports}, ensure_ascii=False))


if __name__ == '__main__':
    main()
