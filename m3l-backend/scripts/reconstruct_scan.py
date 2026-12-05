#!/usr/bin/env python3
"""Create an experimental point-cloud overlay from a recorded iOS scan.

This is not registration, denoising, surface reconstruction or a mesh. Input
scan and model are read-only. All inference is local, and the result directory
is only published after both stages succeed. No experimental scale is applied.
"""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

MAX_FRAME_GAP = 0.1
MIN_STABLE_SECONDS = 1.0
MIN_FRAME_GAP = 0.5
MIN_TRANSLATION_METERS = 0.03
MAX_FRAMES = 5
MIN_FRAMES = 3


def position(frame):
    """Read translation from a finite camera-to-world matrix."""
    matrix = frame.get('cameraToWorld')
    if not isinstance(matrix, list) or len(matrix) != 4:
        return None
    if any(not isinstance(row, list) or len(row) != 4 for row in matrix):
        return None
    try:
        values = [float(v) for row in matrix for v in row]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in values):
        return None
    return (values[3], values[7], values[11])


def select_frames(metadata):
    """Select up to five time-spread frames with normal, continuous tracking.

    A normal run must be at least one second long; its first second is used for
    settling. Each selected frame must be separated from its predecessor in
    time and by at least 3cm camera translation. These are experimental
    heuristics, not guarantees of sharp images, overlap or accurate tracking.
    """
    required = (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major')
    actual = tuple(metadata.get(k) for k in
                   ('schemaVersion', 'coordinateSystem', 'imageCoordinates', 'matrixLayout'))
    if actual != required:
        raise ValueError('需要支持的 iOS ARKit 逐帧元数据')
    frames = metadata.get('frames')
    if not isinstance(frames, list) or not frames:
        raise ValueError('缺少逐帧元数据')

    runs = []
    run = []
    previous_time = None
    for frame in frames:
        try:
            t = float(frame['videoTime'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('帧视频时间无效') from None
        if not math.isfinite(t) or t < 0 or (previous_time is not None and t <= previous_time):
            raise ValueError('帧视频时间必须严格递增')
        frame = dict(frame, videoTime=t)
        valid = frame.get('trackingState') == 'normal' and position(frame) is not None
        if not valid or (run and t - run[-1]['videoTime'] > MAX_FRAME_GAP + 1e-6):
            if run:
                runs.append(run)
            run = []
        if valid:
            run.append(frame)
        previous_time = t
    if run:
        runs.append(run)
    runs = [r for r in runs if r[-1]['videoTime'] - r[0]['videoTime'] >= MIN_STABLE_SECONDS]
    if not runs:
        raise ValueError('没有至少一秒的连续正常追踪；请等待追踪稳定后重新扫描')
    run = max(runs, key=lambda r: r[-1]['videoTime'] - r[0]['videoTime'])
    start = run[0]['videoTime'] + MIN_STABLE_SECONDS
    candidates = [frame for frame in run if frame['videoTime'] >= start]
    if not candidates:
        raise ValueError('正常追踪的有效时长不足；请重新扫描')
    # Downsample candidates by time: nearest-to-target selection below avoids
    # quadratic work on long high-frame-rate recordings.
    sparse = [candidates[0]]
    for frame in candidates[1:]:
        if frame['videoTime'] - sparse[-1]['videoTime'] >= 0.1 - 1e-6:
            sparse.append(frame)
    if sparse[-1] is not candidates[-1]:
        sparse.append(candidates[-1])
    chosen = [sparse[0]]
    end = sparse[-1]['videoTime']
    for index in range(1, MAX_FRAMES):
        target = start + (end - start) * index / (MAX_FRAMES - 1)
        last = chosen[-1]
        p0 = position(last)
        valid = []
        for frame in sparse:
            if frame['videoTime'] - last['videoTime'] < MIN_FRAME_GAP - 1e-6:
                continue
            p = position(frame)
            distance = math.dist(p0, p)
            if distance >= MIN_TRANSLATION_METERS:
                valid.append(frame)
        if valid:
            chosen.append(min(valid, key=lambda f: abs(f['videoTime'] - target)))
    if len(chosen) < MIN_FRAMES:
        raise ValueError('正常追踪期间视角平移不足；请缓慢移动手机并保持场景重叠后重新扫描')
    return chosen


def run_stage(command, label):
    print(label, flush=True)
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env={**os.environ, 'HF_HUB_OFFLINE': '1',
                                                        'TRANSFORMERS_OFFLINE': '1'})
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        # Avoid shipping traceback and local paths to an API client.
        raise RuntimeError(f'{label}失败：{detail[-1200:]}' if detail else f'{label}失败')


def reconstruct(scan, output, model, device='cpu'):
    scan = scan.resolve()
    output = output.resolve()
    model = model.resolve()
    if output.exists():
        raise ValueError('输出目录已存在，不能覆盖')
    if not scan.is_dir() or not (scan / 'video.mp4').is_file():
        raise ValueError('扫描视频不存在')
    if not (scan / 'frame_metadata.json').is_file():
        raise ValueError('扫描缺少逐帧元数据，当前仅支持新版 iOS 扫描')
    if not all((model / name).is_file() for name in
               ('model.safetensors', 'config.json', 'preprocessor_config.json')):
        raise ValueError('深度模型不完整；需要权重及两个配置文件')
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('后端需要安装 ffmpeg 和 ffprobe')
    metadata = json.loads((scan / 'frame_metadata.json').read_text())
    selected = select_frames(metadata)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.reconstruct-', dir=output.parent) as scratch:
        work = Path(scratch)
        depths, cloud = work / 'depth', work / 'cloud'
        scripts = Path(__file__).resolve().parent
        times = [frame['videoTime'] for frame in selected]
        run_stage([sys.executable, str(scripts / 'estimate_depth.py'), str(scan), str(model),
                   str(depths), *[str(t) for t in times], '--device', device], '深度估计')
        cmd = [sys.executable, str(scripts / 'build_point_cloud.py'), str(scan), str(cloud)]
        for frame in selected:
            t = frame['videoTime']
            cmd += ['--frame', str(t), str(depths / f'depth_{t:.6f}.npy')]
        run_stage(cmd, '点云生成')
        ply = cloud / 'combined.ply'
        manifest_path = cloud / 'manifest.json'
        if not ply.is_file() or ply.stat().st_size == 0 or not manifest_path.is_file():
            raise RuntimeError('生成结果不完整')
        manifest = json.loads(manifest_path.read_text())
        # Preserve the computed depth arrays with their PLY; remove temporary paths.
        shutil.move(str(depths), str(cloud / 'depth'))
        for frame in manifest['frameResults']:
            frame['depthFile'] = 'depth/' + Path(frame['depthFile']).name
        manifest['automaticSelection'] = {
            'stableRunMinimumSeconds': MIN_STABLE_SECONDS,
            'settleSeconds': MIN_STABLE_SECONDS,
            'minimumFrameSeparationSeconds': MIN_FRAME_GAP,
            'minimumTranslationMeters': MIN_TRANSLATION_METERS,
            'selectedFrameCount': len(selected),
        }
        manifest['note'] = ('Experimental raw multi-frame point-cloud overlay; no registration, '
                            'denoising, meshing or validated scale correction. Selection does '
                            'not guarantee sharpness or visual overlap.')
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
        if output.exists():
            raise ValueError('输出目录已存在，不能覆盖')
        cloud.rename(output)
    print('点云生成完成', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--model-dir', type=Path, required=True)
    parser.add_argument('--device', choices=['cpu', 'mps'], default='cpu')
    args = parser.parse_args()
    try:
        reconstruct(args.scan_dir, args.output_dir, args.model_dir, args.device)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, RuntimeError) as exc:
        print(f'重建失败：{exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
