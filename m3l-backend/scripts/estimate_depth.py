#!/usr/bin/env python3
"""Estimate metric depth locally for specified video PTS, preserving raw pixel coordinates."""
import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image

EXPECTED_SHA256 = 'e990eb82fbf11b05b7813261196a2b841bdcf5a05f64396724a8987fa90504a3'


def video_orientation(track_transform):
    """Return the display rotation and the inverse turn for raw pixel coordinates."""
    # The affine linear part maps raw sensor pixels to display coordinates.
    values = track_transform[:4]
    if len(values) != 4 or any(not np.isfinite(v) or abs(v - round(v)) > 1e-5 for v in values):
        raise ValueError('Video transform must be an orthogonal quarter turn')
    rotations = {
        (1, 0, 0, 1): (None, 0),
        (0, 1, -1, 0): (Image.Transpose.ROTATE_270, 1),
        (-1, 0, 0, -1): (Image.Transpose.ROTATE_180, 2),
        (0, -1, 1, 0): (Image.Transpose.ROTATE_90, 3),
    }
    turn = tuple(round(v) for v in values)
    if turn not in rotations:
        raise ValueError('Video transform must be an orthogonal quarter turn')
    return rotations[turn]

def main():
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    ap = argparse.ArgumentParser()
    ap.add_argument('scan', type=Path)
    ap.add_argument('model', type=Path)
    ap.add_argument('output', type=Path)
    ap.add_argument('times', nargs='+', type=float)
    ap.add_argument('--device', choices=['cpu', 'mps'], default='cpu')
    args = ap.parse_args()
    if args.output.exists():
        raise ValueError('Output directory already exists; choose a new directory')
    sha = hashlib.file_digest((args.model / 'model.safetensors').open('rb'), 'sha256').hexdigest()
    if sha != EXPECTED_SHA256:
        raise ValueError(f'Unexpected model weight SHA256: {sha}')
    metadata = json.loads((args.scan / 'frame_metadata.json').read_text())
    if (metadata.get('schemaVersion'), metadata.get('imageCoordinates'), metadata.get('matrixLayout')) != (1, 'captured-image-pixels', 'row-major') or metadata.get('coordinateSystem') not in ('arkit-world-y-up-meters', 'arcore-world-y-up-meters'):
        raise ValueError('Unsupported frame metadata format')
    frames = metadata['frames']
    if any(not np.isfinite(t) or t < frames[0]['videoTime'] or t > frames[-1]['videoTime'] for t in args.times):
        raise ValueError('Requested time is outside recorded frame range')
    selected = [min(frames, key=lambda f: abs(f['videoTime'] - t)) for t in args.times]
    if any(abs(frame['videoTime'] - requested) > 0.05 for frame, requested in zip(selected, args.times)):
        raise ValueError('Requested time is over 50 ms from the nearest recorded frame')
    if len({frame['videoTime'] for frame in selected}) != len(selected):
        raise ValueError('Multiple requested times select the same recorded frame')
    if any(f['trackingState'] != 'normal' for f in selected):
        raise ValueError('Requested frame does not have normal tracking')
    upright, inverse_k = video_orientation(metadata['videoTrackTransform'])
    video = args.scan / 'video.mp4'
    probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
        'stream=width,height:frame=best_effort_timestamp_time','-of','json',str(video)]))
    w,h = probe['streams'][0]['width'], probe['streams'][0]['height']
    pts = [float(f['best_effort_timestamp_time']) for f in probe['frames']]
    indices = [min(range(len(pts)),key=lambda i: abs(pts[i]-f['videoTime'])) for f in selected]
    if any(abs(pts[i]-f['videoTime']) > 0.002 or (w,h) != (f['imageWidth'],f['imageHeight']) for i,f in zip(indices,selected)):
        raise ValueError('Video PTS or raw dimensions do not match metadata')
    processor = AutoImageProcessor.from_pretrained(args.model, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(args.model, local_files_only=True).to(args.device).eval()
    args.output.mkdir(parents=True, exist_ok=False)
    for index, frame in zip(indices, selected):
        raw = subprocess.check_output(['ffmpeg','-v','error','-noautorotate','-i',str(video),'-vf',f'select=eq(n\\,{index})',
                                       '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])
        if len(raw) != w*h*3:
            raise ValueError('Failed to decode a complete video frame')
        image = Image.frombytes('RGB',(w,h),raw)
        if upright is not None:
            image = image.transpose(upright)
        batch = processor(images=image, return_tensors='pt').to(args.device)
        start = time.perf_counter()
        with torch.inference_mode():
            output = model(**batch)
            depth = processor.post_process_depth_estimation(output, target_sizes=[(image.height,image.width)])[0]['predicted_depth']
            if args.device == 'mps': torch.mps.synchronize()
        elapsed = time.perf_counter() - start
        depth_raw = np.rot90(depth.cpu().numpy(), inverse_k).copy()
        if depth_raw.shape != (h,w) or not np.isfinite(depth_raw).all() or np.min(depth_raw) <= 0:
            raise ValueError('Invalid depth map')
        path = args.output / f"depth_{frame['videoTime']:.6f}.npy"
        np.save(path, depth_raw.astype(np.float32))
        print(json.dumps({'videoTime': frame['videoTime'], 'pts': pts[index], 'depthPath': str(path),
            'shape': list(depth_raw.shape), 'min': float(depth_raw.min()), 'median': float(np.median(depth_raw)),
            'max': float(depth_raw.max()), 'inferenceSeconds': elapsed, 'device':args.device}),flush=True)

if __name__ == '__main__':
    main()
