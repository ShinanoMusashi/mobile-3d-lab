#!/usr/bin/env python3
"""Compare held-out observations between saved DA3 frame sets."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'local-depth-evidence'))
import trajectory_calibration as calibration
from compare_resolutions import load_run, expected_camera
from run_resolution_evaluation import p90


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata', required=True, type=Path); p.add_argument('--summary', required=True, type=Path)
    p.add_argument('--npz', required=True, nargs=2, type=Path); p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    if a.output.exists(): p.error('output already exists')
    metadata = json.loads(a.metadata.read_text()); summary = json.loads(a.summary.read_text())
    index = summary['startFrame']; extra = summary['extraFrameIndices']; frame = metadata['frames'][index]
    width, height = frame['imageWidth'], frame['imageHeight']; results = []; frame_sets = []
    for path in a.npz:
        run = load_run(path); ids = run['ids']; frame_sets.append(ids)
        if index not in ids or set(ids) & set(extra): p.error('source frame missing or held-out frame used as input')
        i = ids.index(index); depth = run['depth'][i]; h, w = depth.shape
        k, e = expected_camera(frame, width, height, w, h)
        if not np.allclose(k, run['K'][i], atol=1., rtol=.001) or not np.allclose(e, run['E'][i], atol=1e-3, rtol=1e-3): p.error('output camera mismatch')
        depth = cv2.resize(depth, (width,height), interpolation=cv2.INTER_LINEAR)
        def sample(x, y):
            ix, iy = round(x), round(y)
            if not (0 <= ix < width and 0 <= iy < height): return None
            value = float(depth[iy,ix]); return value if math.isfinite(value) and value > 0 else None
        report = calibration.evaluate(summary, metadata, depth.shape, sample)
        observations = {(x['trackIndex'],x['frameIndex']):x['errorPx'] for x in report.get('unscaledExtraViewErrors',[])}
        results.append(observations)
    shared = sorted(set(results[0]) & set(results[1]))
    result = {'frameSets':frame_sets,'heldOutFrames':extra,'tracks':len({x[0] for x in shared}),'observations':len(shared),
              'limitations':['Not an independent ground truth; camera pose and tracked video are shared.',
                             'Raw projections only; no scale fitting.', 'Different frame counts have different sample density.',
                             'Input NPZ provenance and depth convention require independent verification.']}
    if shared:
        result['rawReprojectionPx'] = [{'median':statistics.median(r[k] for k in shared),'p90':p90([r[k] for k in shared])} for r in results]
    else: result['reason'] = 'No common valid held-out track/view observations.'
    with a.output.open('x') as f: json.dump(result,f,indent=2,allow_nan=False); f.write('\n')
    print(json.dumps(result))


if __name__ == '__main__': main()
