#!/usr/bin/env python3
"""Offline DA3-Small pose-conditioned point-cloud experiment.

This is an unregistered overlay, not a mesh or validated metric reconstruction.
The DA3 Python runtime, source and weights are configured outside the web app.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

# Prevent implicit Hugging Face network access even if the caller forgot.
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ.setdefault('OMP_NUM_THREADS', '2')

import numpy as np

from build_point_cloud import project, validate_frame, write_ply
from reconstruct_scan import select_frames

WEIGHT_SHA256 = '364492e38a3a06d221ac75da7f6621ada3f2361cd24fde11ba79091e9f40efcf'
CONFIG_SHA256 = 'a486e29e82b7ab4a7d4cefc1ea4526cfe2ae438a572c8ca98917cfbcde7447d2'
RESOLUTION = 504
MIN_DEPTH = .05
MAX_DEPTH = 20.0
MAX_IMAGE_PIXELS = 4_000_000


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def choose_indices(metadata, requested):
    """Return normal, chronological frames; no guarantees of visual overlap."""
    required = (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major')
    if tuple(metadata.get(k) for k in ('schemaVersion', 'coordinateSystem', 'imageCoordinates', 'matrixLayout')) != required:
        raise ValueError('DA3 目前只支持标准 ARKit 逐帧相机数据。')
    frames = metadata.get('frames')
    if not isinstance(frames, list) or not frames:
        raise ValueError('缺少逐帧相机数据。')
    if requested is None:
        selected = select_frames(metadata)
        times_to_index = {frame['videoTime']: i for i, frame in enumerate(frames)}
        indices = [times_to_index[frame['videoTime']] for frame in selected]
    else:
        indices = list(requested)
    if (not 3 <= len(indices) <= 5 or any(type(i) is not int for i in indices)
            or indices != sorted(set(indices)) or indices[0] < 0 or indices[-1] >= len(frames)):
        raise ValueError('请选择 3–5 个递增且不重复的有效帧编号。')
    # The calibration requires metric pose translations with a meaningful baseline.
    poses = []
    for i in indices:
        f = frames[i]
        if f.get('trackingState') != 'normal':
            raise ValueError('所选帧必须是正常相机追踪状态。')
        try:
            t = float(f['videoTime']); pose = np.asarray(f['cameraToWorld'], dtype=np.float64)
            if not np.isfinite(t) or t < 0 or pose.shape != (4, 4) or not np.isfinite(pose).all():
                raise ValueError
            poses.append(pose[:3, 3])
        except (KeyError, TypeError, ValueError):
            raise ValueError('帧时间或相机位姿无效。') from None
    if max(float(np.linalg.norm(a-b)) for a in poses for b in poses) < .03:
        raise ValueError('所选帧的相机位移不足 3 厘米，无法可靠对齐尺度。')
    return indices


def opencv_world_to_camera(pose):
    q = np.diag([1., -1., -1.]); r = q @ pose[:3, :3].T
    result = np.eye(4, dtype=np.float64)
    result[:3, :3] = r
    result[:3, 3] = -r @ pose[:3, 3]
    return result


def check_prediction(prediction, frames, width, height):
    """Refuse unhandled output crops, axis changes and invalid model results."""
    depths = np.asarray(prediction.depth)
    intrinsics = np.asarray(prediction.intrinsics)
    extrinsics = np.asarray(prediction.extrinsics)
    n = len(frames)
    if (depths.ndim != 3 or depths.shape[0] != n or min(depths.shape[1:]) < 2
            or intrinsics.shape != (n, 3, 3) or extrinsics.shape not in ((n, 3, 4), (n, 4, 4))
            or not np.isfinite(intrinsics).all() or not np.isfinite(extrinsics).all()):
        raise ValueError('DA3 输出的深度或相机参数格式无效。')
    h, w = depths.shape[1:]
    if max(h, w) > RESOLUTION or min(h, w) < 2 or h*w > RESOLUTION*RESOLUTION:
        raise ValueError('DA3 输出分辨率不受支持。')
    for i, f in enumerate(frames):
        k, pose = validate_frame(f, width, height)
        expected_k = np.diag([w/width, h/height, 1.]) @ k
        expected_e = opencv_world_to_camera(pose)
        if (not np.allclose(intrinsics[i], expected_k, atol=1., rtol=.001)
                or not np.allclose(extrinsics[i, :3, :], expected_e[:3, :], atol=1e-3, rtol=1e-3)):
            raise ValueError('DA3 输出相机与输入不一致或使用了未支持的裁剪。')
        valid = np.isfinite(depths[i]) & (depths[i] >= MIN_DEPTH) & (depths[i] <= MAX_DEPTH)
        if valid.mean() < .5:
            raise ValueError('DA3 的有效深度不足，无法生成点云。')
    return depths, intrinsics


def publish_files(staging, output):
    """Reserve destination exclusively; never replace files owned by others.

    Callers must expose artifacts only when the job has reached completed.
    Manifest is linked last. An interrupted publish can leave an incomplete
    output directory; existing files/directories are never overwritten.
    """
    created = []
    output.mkdir(exist_ok=False)
    try:
        paths = sorted(staging.iterdir(), key=lambda p: (p.name == 'manifest.json', p.name))
        for source in paths:
            if not source.is_file() or source.is_symlink():
                raise ValueError('暂存输出包含不支持的文件类型。')
            destination = output / source.name
            os.link(source, destination)  # exclusive creation, same filesystem
            created.append(destination)
    except Exception:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        try:
            output.rmdir()
        except OSError:
            pass
        raise


def reconstruct(scan, output, model_dir, requested=None):
    import cv2
    import torch
    from depth_anything_3.api import DepthAnything3
    from m3l_backend.trajectory_diagnostic import _decode, _probe

    scan, output, model_dir = scan.resolve(), output.resolve(), model_dir.resolve()
    if output.exists():
        raise ValueError('DA3 输出目录已存在，不能覆盖。')
    if (output == scan or output in scan.parents or output == model_dir
            or output in model_dir.parents or model_dir in output.parents):
        raise ValueError('输出目录不能覆盖扫描或模型目录。')
    if not scan.is_dir() or not (scan/'video.mp4').is_file() or not (scan/'frame_metadata.json').is_file():
        raise ValueError('缺少扫描视频或逐帧相机数据。')
    if not output.parent.is_dir():
        raise ValueError('输出目录的父目录不存在。')
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('DA3 重建需要 ffmpeg 和 ffprobe。')
    if digest(model_dir/'model.safetensors') != WEIGHT_SHA256 or digest(model_dir/'config.json') != CONFIG_SHA256:
        raise ValueError('DA3 模型权重或配置不匹配已验证的 Small 版本。')
    metadata = json.loads((scan/'frame_metadata.json').read_text())
    indices = choose_indices(metadata, requested)
    frames = [metadata['frames'][i] for i in indices]
    width, height, times = _probe(scan/'video.mp4')
    if width <= 1 or height <= 1 or width*height > MAX_IMAGE_PIXELS or len(times) != len(metadata['frames']):
        raise ValueError('视频尺寸或帧数与相机数据不一致。')
    Ks, poses, exts = [], [], []
    for index, frame in zip(indices, frames):
        if not np.isfinite(times[index]) or abs(times[index]-float(frame['videoTime'])) > .002:
            raise ValueError('视频帧时间戳与相机数据不一致。')
        k, pose = validate_frame(frame, width, height)
        Ks.append(k); poses.append(pose); exts.append(opencv_world_to_camera(pose))
    images = [cv2.cvtColor(im, cv2.COLOR_BGR2RGB) for im in _decode(scan/'video.mp4', indices, width, height)]
    torch.set_num_threads(2)
    model = DepthAnything3.from_pretrained(str(model_dir)).to('cpu').eval()
    prediction = model.inference(images, extrinsics=np.asarray(exts), intrinsics=np.asarray(Ks),
                                 process_res=RESOLUTION, process_res_method='upper_bound_resize',
                                 align_to_input_ext_scale=True)
    depths, intrinsics = check_prediction(prediction, frames, width, height)
    h, w = depths.shape[1:]
    rgb = getattr(prediction, 'processed_images', None)
    if rgb is None:
        rgb = np.stack([cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA) for image in images])
    rgb = np.asarray(rgb)
    if rgb.shape != (len(indices), h, w, 3) or rgb.dtype != np.uint8:
        raise ValueError('DA3 处理后的图像尺寸或颜色格式不匹配深度。')
    with tempfile.TemporaryDirectory(prefix='.da3-reconstruct-', dir=output.parent) as temporary:
        staging = Path(temporary)
        point_sets, color_sets, report_frames = [], [], []
        for number, (index, frame, depth, image, k, pose) in enumerate(zip(indices, frames, depths, rgb, intrinsics, poses)):
            points, colors, valid_depth = project(image, depth, k, pose, 1, MIN_DEPTH, MAX_DEPTH)
            ply_name = f'frame_{number:03d}.ply'; depth_name = f'depth_{number:03d}.npy'
            write_ply(staging/ply_name, points, colors)
            np.save(staging/depth_name, depth.astype(np.float32))
            point_sets.append(points); color_sets.append(colors)
            report_frames.append({'frameIndex': index, 'videoTime': float(frame['videoTime']),
                                  'trackingState': frame['trackingState'], 'ply': ply_name,
                                  'depthFile': depth_name, 'pointCount': len(points),
                                  'depthMedianMeters': float(np.median(valid_depth)),
                                  'intrinsicsProcessed': np.asarray(k).tolist()})
        write_ply(staging/'combined.ply', np.concatenate(point_sets), np.concatenate(color_sets))
        manifest = {'model': 'Depth Anything 3 Small', 'modelWeightSHA256': WEIGHT_SHA256,
                    'modelConfigSHA256': CONFIG_SHA256, 'depthConvention': 'assumed optical-axis Z depth',
                    'worldCoordinates': 'arkit-world-y-up-meters', 'imageCoordinates': 'unrotated captured image, resized',
                    'poseAlignment': 'DA3 aligned to supplied ARKit poses; absolute scale unvalidated',
                    'modelInputResolution': [h, w], 'depthValidityRangeMeters': [MIN_DEPTH, MAX_DEPTH],
                    'frameResults': report_frames,
                    'automaticSelection': {'selectedFrameCount': len(indices), 'method': 'stable temporal spread' if requested is None else 'user selected'},
                    'note': 'Experimental unregistered point-cloud overlay; no object segmentation, fusion, mesh, physical scale or accuracy validation.'}
        (staging/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)+'\n')
        publish_files(staging, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--model-dir', type=Path, required=True)
    parser.add_argument('--frames', type=int, nargs='+', help='3–5 chronological frame indices; omit for automatic selection')
    args = parser.parse_args()
    try:
        reconstruct(args.scan_dir, args.output_dir, args.model_dir, args.frames)
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError, ImportError) as exc:
        print(f'DA3 重建失败：{exc}', file=sys.stderr)
        return 1
    print('DA3 实验点云生成完成。', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
