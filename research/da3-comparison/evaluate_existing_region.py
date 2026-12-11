#!/usr/bin/env python3
"""Evaluate a second ROI using the exact saved DA3 resolution runs."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'local-depth-evidence'))
import trajectory_calibration as calibration
from run_resolution_evaluation import digest, summarize


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs-dir', type=Path, required=True)
    p.add_argument('--metadata', type=Path, required=True)
    p.add_argument('--summary', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    if a.output.exists(): p.error('output already exists')
    initial = json.loads((a.runs_dir / 'resolution-comparison.json').read_text())
    if digest(a.metadata) != initial['inputSha256']['metadata']:
        p.error('metadata differs from model input')
    metadata = json.loads(a.metadata.read_text()); summary = json.loads(a.summary.read_text())
    ids = initial['frameIndices']; extras = initial['heldOutExtraFrames']
    if summary.get('startFrame') not in ids or summary.get('extraFrameIndices') != extras:
        p.error('summary frame or validation views differ from model run')
    if set(ids).intersection(extras): p.error('validation view was a model input')
    reports = {}
    for res in (280, 504):
        folder = a.runs_dir / str(res)
        report = json.loads((folder / 'comparison.json').read_text())
        with np.load(folder / 'da3-depth.npz', allow_pickle=False) as data:
            if data['frame_indices'].tolist() != ids: p.error('NPZ frame mismatch')
            depth = data['depth'][ids.index(summary['startFrame'])]
        frame = metadata['frames'][summary['startFrame']]
        depth = cv2.resize(depth, (frame['imageWidth'], frame['imageHeight']), interpolation=cv2.INTER_LINEAR)
        def sample(x, y):
            ix, iy = round(x), round(y)
            if not (0 <= iy < depth.shape[0] and 0 <= ix < depth.shape[1]): return None
            value = float(depth[iy, ix])
            return value if math.isfinite(value) and value > 0 else None
        report['comparisons']['DA3'] = calibration.evaluate(summary, metadata, depth.shape, sample)
        reports[res] = report
    hashes = dict(initial['inputSha256']); hashes['summary'] = hashlib.sha256(a.summary.read_bytes()).hexdigest()
    seconds = {res: initial['runs'][str(res)]['wallSeconds'] for res in (280, 504)}
    result = summarize(reports, ids, extras, hashes, seconds)
    result['limitations'].append('Existing fixed-input depth maps were reused; no new inference was performed for this region.')
    with a.output.open('x') as file:
        json.dump(result, file, ensure_ascii=False, indent=2, allow_nan=False); file.write('\n')
    print(json.dumps(result['commonObservations'], ensure_ascii=False))


if __name__ == '__main__':
    main()
