#!/usr/bin/env python3
"""Compare manually selected cap/support patches without calibrating depth."""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from compare_resolutions import load_run, expected_camera
from pointcloud_comparison import world_points
from m3l_backend.trajectory_diagnostic import _decode, _probe


def rectangle(values, width, height):
    x0, y0, x1, y1 = values
    if not (0 <= x0 < x1 < width and 0 <= y0 < y1 < height):
        raise ValueError('ROI must be nonempty and inside the raw image')
    return values


def sample_y(run, index, frame, width, height, roi):
    j = run['ids'].index(index)
    depth = run['depth'][j]; h, w = depth.shape
    k, e = expected_camera(frame, width, height, w, h)
    if not np.allclose(k, run['K'][j], atol=1., rtol=.001) or not np.allclose(e, run['E'][j], atol=1e-3, rtol=1e-3):
        raise ValueError('model output camera mismatch')
    yy, xx = np.indices((h, w)); x0, y0, x1, y1 = roi
    mask = ((xx * width / w >= x0) & (xx * width / w < x1) &
            (yy * height / h >= y0) & (yy * height / h < y1) &
            np.isfinite(depth) & (depth > .05) & (depth < 20.))
    if mask.sum() < 4: raise ValueError('not enough finite patch samples')
    return world_points(depth, run['K'][j], run['E'][j]).reshape(h, w, 3)[:, :, 1][mask]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--scan-dir', required=True, type=Path)
    p.add_argument('--npz', required=True, nargs='+', type=Path)
    p.add_argument('--labels', required=True, nargs='+')
    p.add_argument('--frame', required=True, type=int)
    p.add_argument('--cap', nargs=4, type=int, required=True)
    p.add_argument('--support', nargs=4, type=int, required=True)
    p.add_argument('--measured-cm', type=float, required=True)
    p.add_argument('--out', required=True, type=Path)
    a = p.parse_args(); scan = a.scan_dir.resolve(); out = a.out.resolve()
    if out.exists() or out == scan or scan in out.parents or len(a.npz) != len(a.labels):
        p.error('output must be new and outside scan; labels must match inputs')
    if not np.isfinite(a.measured_cm) or a.measured_cm <= 0: p.error('invalid measured height')
    metadata = json.loads((scan / 'frame_metadata.json').read_text()); frames = metadata['frames']
    if tuple(metadata.get(k) for k in ('schemaVersion','coordinateSystem','imageCoordinates','matrixLayout')) != (1,'arkit-world-y-up-meters','captured-image-pixels','row-major'):
        p.error('unsupported metadata')
    w, h, times = _probe(scan / 'video.mp4')
    if a.frame < 0 or a.frame >= len(frames) or len(times) != len(frames): p.error('frame mismatch')
    frame = frames[a.frame]
    if frame['trackingState'] != 'normal' or abs(times[a.frame]-frame['videoTime']) > .002 or (frame['imageWidth'],frame['imageHeight']) != (w,h):
        p.error('frame timestamps, tracking or dimensions mismatch')
    cap, support = rectangle(a.cap,w,h), rectangle(a.support,w,h)
    reports = []
    for name, path in zip(a.labels, a.npz):
        run = load_run(path)
        if a.frame not in run['ids']: p.error('frame absent from a run')
        top = sample_y(run,a.frame,frame,w,h,cap); base = sample_y(run,a.frame,frame,w,h,support)
        height_cm = 100 * (float(np.median(top))-float(np.median(base)))
        reports.append({'label':name,'capSamples':len(top),'supportSamples':len(base),
                        'capMedianWorldYM':float(np.median(top)),'supportMedianWorldYM':float(np.median(base)),
                        'medianVerticalDifferenceCm':height_cm,
                        'differenceFromMeasuredCm':height_cm-a.measured_cm,
                        'patchSpreadCm':[100*(float(np.percentile(top,10))-float(np.percentile(base,90))),100*(float(np.percentile(top,90))-float(np.percentile(base,10)))]})
    img = _decode(scan/'video.mp4',[a.frame],w,h)[0].copy()
    for roi, color, label in [(cap,(0,255,255),'CAP PATCH'),(support,(255,255,0),'SUPPORT PATCH')]:
        x0,y0,x1,y1=roi; cv2.rectangle(img,(x0,y0),(x1,y1),color,3); cv2.putText(img,label,(x0,max(25,y0-12)),cv2.FONT_HERSHEY_SIMPLEX,.8,color,2,cv2.LINE_AA)
    out.mkdir(parents=True,exist_ok=False)
    if not cv2.imwrite(str(out/'annotated-rois.png'),img): raise OSError('cannot save annotation')
    report={'frameIndex':a.frame,'capRoiRawPixels':cap,'supportRoiRawPixels':support,'measuredHeightCm':a.measured_cm,'runs':reports,
            'limitations':['Patch difference in ARKit world Y is only a rough height proxy; patches are manually selected and not verified bottle top/bottom centers.',
                           'Support patch may not have same height as the actual bottle base; no fitted plane or segmentation.',
                           'Patch percentile spread is not an uncertainty interval.',
                           'Camera calibration, poses, scale and predicted depths are not independently validated.',
                           'The user-provided measurement is reported only as comparison; it is not used to adjust any depth.']}
    (out/'height-proxy.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__': main()
