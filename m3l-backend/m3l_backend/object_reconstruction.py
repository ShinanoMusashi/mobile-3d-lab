"""Manual object candidate previews and conservative cross-view evidence for DA3."""
import base64
import json
import logging
import math
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Annotated

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from m3l_backend.object_cloud import ObjectFrame, build_object_cloud
from m3l_backend.object_mask import segment_candidate
from m3l_backend.trajectory_jobs import load_metadata
from m3l_backend.trajectory_diagnostic import _decode, _probe

logger = logging.getLogger(__name__)
MAX_PREVIEWS = 30


class Region(BaseModel):
    model_config = ConfigDict(extra='forbid')
    frameIndex: Annotated[int, Field(strict=True, ge=0)]
    rect: list[float] = Field(min_length=4, max_length=4)

    @model_validator(mode='after')
    def check_rect(self):
        x, y, w, h = self.rect
        if not all(math.isfinite(v) for v in self.rect) or min(x, y) < 0 or w <= 0 or h <= 0 or x+w > 1 or y+h > 1:
            raise ValueError('框选坐标必须位于画面内')
        return self


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    regions: list[Region] = Field(min_length=3, max_length=5)


class ObjectRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    previewId: str


def canonical_id(value):
    try:
        result = str(uuid.UUID(value))
        if result != value:
            raise ValueError
        return result
    except (ValueError, TypeError, AttributeError):
        raise ValueError('无效的结果编号') from None


def write_ply(path, points, colors):
    vertices = np.empty(len(points), dtype=[('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('red', 'u1'), ('green', 'u1'), ('blue', 'u1')])
    vertices['x'], vertices['y'], vertices['z'] = points.T
    vertices['red'], vertices['green'], vertices['blue'] = colors.T
    header = ('ply\nformat binary_little_endian 1.0\n' f'element vertex {len(vertices)}\n'
              'property float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
    with path.open('xb') as f:
        f.write(header.encode('ascii'))
        vertices.tofile(f)


def load_images(store, scan_id, indices):
    metadata = load_metadata(store, scan_id)
    video = store.video_path(scan_id)
    width, height, times = _probe(video)
    if width <= 1 or height <= 1 or width*height > 4_000_000 or len(times) != len(metadata.frames):
        raise ValueError('视频尺寸或帧数与相机数据不一致')
    for index in indices:
        frame = metadata.frames[index]
        if ((frame.imageWidth, frame.imageHeight) != (width, height) or not math.isfinite(times[index])
                or abs(times[index] - frame.videoTime) > .002):
            raise ValueError('视频帧时间或尺寸与相机数据不一致')
    return _decode(video, indices, width, height)


class ObjectManager:
    def __init__(self, store, da3):
        self.store, self.da3 = store, da3
        self.lock = threading.Lock()

    def _job(self, scan_id, job_id):
        canonical_id(job_id)
        if self.store.get(scan_id) is None or self.da3.point_cloud(scan_id, job_id) is None:
            raise ValueError('找不到已完成的 DA3 重建')
        return self.da3._run_dir(scan_id, job_id)

    def _input(self, scan_id, job_id):
        job = self._job(scan_id, job_id)
        manifest = json.loads((job/'result'/'manifest.json').read_text())
        frames = manifest['frameResults']
        if not 3 <= len(frames) <= 5:
            raise ValueError('DA3 帧数无效')
        return job, frames

    def preview(self, scan_id, job_id, request):
        if not self.lock.acquire(blocking=False):
            raise ValueError('已有目标处理任务进行中，请稍后重试')
        destination = None
        try:
            job, frames = self._input(scan_id, job_id)
            if [r.frameIndex for r in request.regions] != [f['frameIndex'] for f in frames]:
                raise ValueError('请按顺序框选此 DA3 结果的所有帧')
            root = job/'object-experiments'
            root.mkdir(exist_ok=True)
            if sum(p.is_dir() for p in root.iterdir()) >= MAX_PREVIEWS:
                raise ValueError('该 DA3 结果的目标预览已达到数量上限')
            identifier = str(uuid.uuid4())
            destination = root/identifier
            destination.mkdir(exist_ok=False)
            previews = []
            images = load_images(self.store, scan_id, [r.frameIndex for r in request.regions])
            for i, (region, frame, image) in enumerate(zip(request.regions, frames, images)):
                depth_path = job/'result'/f'depth_{i:03}.npy'
                depth = np.load(depth_path, allow_pickle=False, mmap_mode='r')
                if depth.ndim != 2 or min(depth.shape) < 2 or depth.size > 504*504:
                    raise ValueError('DA3 深度尺寸无效')
                image = cv2.cvtColor(cv2.resize(image, (depth.shape[1], depth.shape[0]), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
                mask, overlay, diagnostics = segment_candidate(image, region.rect)
                np.save(destination/f'mask_{i:03}.npy', mask, allow_pickle=False)
                ok, encoded = cv2.imencode('.png', cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
                if not ok:
                    raise ValueError('无法保存画面')
                (destination/f'image_{i:03}.png').write_bytes(encoded.tobytes())
                ok, overlay_png = cv2.imencode('.png', cv2.cvtColor(overlay, cv2.COLOR_RGB2BGR))
                if not ok:
                    raise ValueError('无法生成轮廓预览')
                previews.append({'frameIndex': region.frameIndex, 'overlayDataUrl': 'data:image/png;base64,'+base64.b64encode(overlay_png).decode('ascii'), 'diagnostics': diagnostics})
            (destination/'preview.json').write_text(json.dumps({'frameIndices': [f['frameIndex'] for f in frames], 'regions': [r.model_dump() for r in request.regions]}, allow_nan=False))
            return {'previewId': identifier, 'frames': previews}
        except Exception:
            if destination is not None:
                shutil.rmtree(destination, ignore_errors=True)
            raise
        finally:
            self.lock.release()

    def generate(self, scan_id, job_id, request):
        if not self.lock.acquire(blocking=False):
            raise ValueError('已有目标处理任务进行中，请稍后重试')
        try:
            job, results = self._input(scan_id, job_id)
            identifier = canonical_id(request.previewId)
            path = job/'object-experiments'/identifier
            preview = json.loads((path/'preview.json').read_text())
            if preview['frameIndices'] != [f['frameIndex'] for f in results]:
                raise ValueError('预览和 DA3 帧不匹配')
            metadata = json.loads(self.store.frame_metadata_path(scan_id).read_text())
            frames = []
            for i, result in enumerate(results):
                depth = np.load(job/'result'/f'depth_{i:03}.npy', allow_pickle=False)
                mask = np.load(path/f'mask_{i:03}.npy', allow_pickle=False)
                bgr = cv2.imread(str(path/f'image_{i:03}.png'), cv2.IMREAD_COLOR)
                if bgr is None:
                    raise ValueError('预览画面已损坏')
                frames.append(ObjectFrame(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), depth,
                                          np.asarray(result['intrinsicsProcessed']),
                                          np.asarray(metadata['frames'][result['frameIndex']]['cameraToWorld']), mask))
            cloud = build_object_cloud(frames)
            categories = cloud.categories()
            counts = {name: int(np.count_nonzero(indices)) for name, indices in categories.items()}
            source_count = sum(int(frame['pointCount']) for frame in results)
            report = {'totalPoints': len(cloud.points), 'categories': counts,
                      'sourcePointCount': source_count,
                      'candidateFraction': len(cloud.points) / source_count if source_count else None,
                      'perFramePoints': [{'frameIndex': result['frameIndex'], 'points': int(np.count_nonzero(cloud.source_frame == i))} for i, result in enumerate(results)],
                      'viewObservations': {'support': int(cloud.support_views.sum()), 'conflict': int(cloud.conflict_views.sum()),
                                           'unknown': int(cloud.unknown_views.sum()), 'occludedSubsetOfUnknown': int(cloud.occluded_views.sum())},
                      'supportTolerance': 'max(0.03 m, 3% of depth)',
                      'note': '候选轮廓及深度均未验证；多视角一致不代表实际精度。遮挡或未观察到的点为未知；不生成网格。'}
            # Both files are published exclusively; report is written last.
            output = path/'result'
            try:
                output.mkdir(exist_ok=False)
            except FileExistsError:
                raise ValueError('该预览已经生成，请重新框选以创建新结果')
            all_path, supported_path, report_path = output/'object.ply', output/'supported.ply', output/'report.json'
            try:
                write_ply(all_path, cloud.points, cloud.colors)
                supported = categories['supported']
                if supported.any():
                    write_ply(supported_path, cloud.points[supported], cloud.colors[supported])
                pending = output/'.report.pending'
                with pending.open('x') as f:
                    json.dump(report, f, ensure_ascii=False, allow_nan=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.link(pending, report_path)
                pending.unlink()
            except Exception:
                shutil.rmtree(output, ignore_errors=True)
                raise
            base = f'/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-reconstruction/{identifier}'
            return {'objectId': identifier, 'pointCloudUrl': base+'/point-cloud',
                    'supportedPointCloudUrl': base+'/supported-point-cloud' if supported.any() else None,
                    'report': report}
        except FileNotFoundError:
            raise ValueError('找不到已审核的候选轮廓，请重新预览') from None
        finally:
            self.lock.release()

    def artifact(self, scan_id, job_id, object_id, supported=False):
        try:
            job = self._job(scan_id, job_id)
            path = job/'object-experiments'/canonical_id(object_id)/'result'
            if not (path/'report.json').is_file():
                return None
            json.loads((path/'report.json').read_text())
            artifact = path/('supported.ply' if supported else 'object.ply')
            return artifact if artifact.is_file() else None
        except (ValueError, OSError):
            return None

    def history(self, scan_id, job_id):
        job = self._job(scan_id, job_id)
        root = job/'object-experiments'
        if not root.is_dir():
            return []
        entries = []
        for preview in root.iterdir():
            try:
                canonical_id(preview.name)
                report_path = preview/'result'/'report.json'
                report = json.loads(report_path.read_text())
                if not (preview/'result'/'object.ply').is_file():
                    continue
                base = f'/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-reconstruction/{preview.name}'
                entries.append((report_path.stat().st_mtime_ns, preview.name,
                    {'objectId': preview.name, 'pointCloudUrl': base+'/point-cloud',
                     'supportedPointCloudUrl': base+'/supported-point-cloud' if (preview/'result'/'supported.ply').is_file() else None,
                     'report': report}))
            except (OSError, ValueError, TypeError):
                continue
        entries.sort(key=lambda x: (-x[0], x[1]))
        return [entry[2] for entry in entries[:MAX_PREVIEWS]]

    def discard_preview(self, scan_id, job_id, preview_id):
        if not self.lock.acquire(blocking=False):
            raise ValueError('已有目标处理任务进行中，请稍后重试')
        try:
            job = self._job(scan_id, job_id)
            preview = job/'object-experiments'/canonical_id(preview_id)
            if not (preview/'preview.json').is_file():
                raise ValueError('找不到候选轮廓预览')
            if (preview/'result').exists():
                raise ValueError('已生成的目标结果不能通过此操作删除')
            shutil.rmtree(preview)
        finally:
            self.lock.release()
