"""Manual cap-to-support diagnostic based on an existing DA3 result."""
import base64
import json
import math
from typing import Annotated

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from m3l_backend.height_measurement import HeightFrame, measure_height
from m3l_backend.object_reconstruction import load_images


class HeightRegion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    frameIndex: Annotated[int, Field(strict=True, ge=0)]
    topRect: list[Annotated[float, Field(strict=True)]] = Field(min_length=4, max_length=4)
    supportRect: list[Annotated[float, Field(strict=True)]] = Field(min_length=4, max_length=4)

    @model_validator(mode='after')
    def validate_rects(self):
        for rect in (self.topRect, self.supportRect):
            x, y, w, h = rect
            if not all(math.isfinite(v) for v in rect) or x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > 1 or y+h > 1:
                raise ValueError('选区必须在画面范围内')
        return self


class HeightRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    regions: list[HeightRegion] = Field(min_length=1, max_length=5)
    referenceHeightCm: Annotated[float, Field(strict=True, gt=0, le=1000, allow_inf_nan=False)] | None = None

    @model_validator(mode='after')
    def validate_frames(self):
        ids = [r.frameIndex for r in self.regions]
        if ids != sorted(set(ids)):
            raise ValueError('帧编号必须递增且不重复')
        return self


class HeightDiagnostic:
    def __init__(self, store, objects):
        self.store, self.objects = store, objects

    def run(self, scan_id, job_id, request):
        if not self.objects.lock.acquire(blocking=False):
            raise ValueError('已有目标处理任务进行中，请稍后重试')
        try:
            job, rows = self.objects._input(scan_id, job_id)
            by_id = {row['frameIndex']: (i, row) for i, row in enumerate(rows)}
            if any(region.frameIndex not in by_id for region in request.regions):
                raise ValueError('所选帧不属于这个 DA3 结果')
            metadata = json.loads(self.store.frame_metadata_path(scan_id).read_text())
            frames = []
            for region in request.regions:
                i, row = by_id[region.frameIndex]
                depth = np.load(job/'result'/f'depth_{i:03}.npy', allow_pickle=False)
                frames.append(HeightFrame(region.frameIndex, depth, np.asarray(row['intrinsicsProcessed']),
                                          np.asarray(metadata['frames'][region.frameIndex]['cameraToWorld']),
                                          tuple(region.topRect), tuple(region.supportRect)))
            report = measure_height(frames)
            manifest = json.loads((job/'result'/'manifest.json').read_text())
            report['provenance'] = {'scanId': scan_id, 'jobId': job_id, 'model': manifest.get('model'),
                                    'modelWeightSHA256': manifest.get('modelWeightSHA256'),
                                    'depthConvention': manifest.get('depthConvention'),
                                    'coordinateSystem': manifest.get('worldCoordinates'),
                                    'images': [{'frameIndex': frame.frame_index,
                                                'videoTime': metadata['frames'][frame.frame_index]['videoTime'],
                                                'originalSize': [metadata['frames'][frame.frame_index]['imageWidth'], metadata['frames'][frame.frame_index]['imageHeight']],
                                                'depthSize': [frame.depth.shape[1], frame.depth.shape[0]]} for frame in frames],
                                    'regions': [region.model_dump() for region in request.regions]}
            report['referenceComparison'] = None
            ref = request.referenceHeightCm
            measured = report['frameMedianMeters'] * 100
            if ref is not None and measured > 0:
                report['referenceComparison'] = {'referenceHeightCm': ref, 'estimatedHeightProxyCm': measured,
                                                 'signedDifferenceCm': measured-ref,
                                                 'absoluteDifferenceCm': abs(measured-ref),
                                                 'relativeDifferencePercent': (measured-ref)/ref*100,
                                                 'note': '参考高度仅用于结果对照，不参与模型推理或尺度调整。'}
            images = load_images(self.store, scan_id, [r.frameIndex for r in request.regions])
            output = []
            for frame, result, image in zip(frames, report['frames'], images):
                h, w = frame.depth.shape
                image = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
                # OpenCV uses BGR; match the blue/orange selection colours in the UI.
                for patch, color, label in ((result['top'], (255, 213, 75), 'TOP'), (result['support'], (74, 176, 255), 'SUPPORT')):
                    x, y, bw, bh = patch['boundsProcessedPixels']
                    cv2.rectangle(image, (x, y), (x+bw-1, y+bh-1), color, 2)
                    cv2.putText(image, label, (x, max(12, y-4)), cv2.FONT_HERSHEY_SIMPLEX, .4, color, 1, cv2.LINE_AA)
                ok, png = cv2.imencode('.png', image)
                if not ok:
                    raise ValueError('无法生成选区叠加图')
                output.append({'frameIndex': frame.frame_index,
                               'overlayDataUrl': 'data:image/png;base64,'+base64.b64encode(png).decode('ascii')})
            return {'report': report, 'frames': output}
        finally:
            self.objects.lock.release()
