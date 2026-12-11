#!/usr/bin/env python3
"""Run matching DA3 trajectory evaluations at 280 and 504, offline."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

RESOLUTIONS = (280, 504)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def p90(values):
    values = sorted(values); x = .9 * (len(values) - 1); lo = int(x)
    return values[lo] * (1 - (x - lo)) + values[min(lo + 1, len(values) - 1)] * (x - lo)


def observation_map(result, allowed_frames):
    report = result['comparisons']['DA3']
    observations = report.get('unscaledExtraViewErrors')
    if observations is None and report.get('status') == 'insufficient_evidence': return {}
    if not isinstance(observations, list): raise ValueError('missing unscaled held-out observations')
    found = {}
    for item in observations:
        track, frame, error = item['trackIndex'], item['frameIndex'], item['errorPx']
        if type(track) is not int or track < 0 or type(frame) is not int or frame not in allowed_frames or isinstance(error, bool) or not isinstance(error, (int, float)) or not math.isfinite(error) or error < 0:
            raise ValueError('invalid held-out observation')
        key = (track, frame)
        if key in found: raise ValueError('duplicate held-out observation')
        found[key] = float(error)
    return found


def summarize(reports, indices, extra_frames, hashes, seconds):
    if set(reports) != set(RESOLUTIONS): raise ValueError('both resolution reports are required')
    outputs = {}
    for res in RESOLUTIONS:
        report = reports[res]; inputs = report['inputs']; shape = inputs.get('modelOutputShape')
        if inputs['frameIndices'] != indices or inputs['resolution'] != res or inputs['diagnosticStart'] not in indices: raise ValueError('compare.py returned inconsistent inputs')
        if not isinstance(shape, list) or len(shape) != 3 or shape[0] != len(indices) or any(type(x) is not int or x < 1 for x in shape): raise ValueError('invalid actual model output shape')
        duration = report['inferenceSeconds']
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration < 0: raise ValueError('invalid inference time')
        metrics = report['comparisons']['DA3']
        outputs[str(res)] = {'requestedResolution': res, 'actualDepthShape': shape, 'inferenceSeconds': duration, 'wallSeconds': seconds[res], 'status': metrics['status'], 'reason': metrics.get('reason'), 'heldOutTrackCount': metrics['heldOutTrackCount'], 'validRawObservations': len(observation_map(report, set(extra_frames))), 'perRunRawPairedWithScaledPx': metrics.get('rawReprojectionPx')}
    if reports[280]['inputs']['diagnosticStart'] != reports[504]['inputs']['diagnosticStart']: raise ValueError('diagnostic start mismatch')
    a = observation_map(reports[280], set(extra_frames)); b = observation_map(reports[504], set(extra_frames))
    common = sorted(set(a) & set(b))
    shared = {'observationCount': len(common), 'trackCount': len({k[0] for k in common}), 'extraFrames': sorted({k[1] for k in common})}
    if common:
        shared['rawReprojectionPx'] = {str(res): {'median': statistics.median([source[k] for k in common]), 'p90': p90([source[k] for k in common])} for res, source in [(280,a),(504,b)]}
    else: shared['reason'] = 'No common valid held-out observations; no comparison possible.'
    return {'schemaVersion': 1, 'frameIndices': indices, 'heldOutExtraFrames': extra_frames, 'inputSha256': hashes, 'runs': outputs, 'commonObservations': shared, 'limitations': ['Raw depth errors use the exact same held-out track/view pairs; no local scale correction is applied.', 'Additional views share the original video, phone pose and tracking and are not ground truth.', 'Results do not establish physical height or justify editing a point cloud.', 'Depth NPY provenance and its axial convention cannot be determined from the NPY file.']}


def run(args, runner=subprocess.run):
    scan, output = args.scan_dir.resolve(), args.output_dir.resolve()
    if output.exists() or output == scan or scan in output.parents: raise ValueError('output must be a new directory outside the scan')
    source_files = {'summary':args.summary, 'metadata':scan/'frame_metadata.json', 'video':scan/'video.mp4', 'da2Depth':args.da2_depth, 'weights':args.weights/'model.safetensors', 'modelConfig':args.weights/'config.json'}
    source_files = {key: path.resolve(strict=True) for key,path in source_files.items()}
    if args.weights.resolve() == output or args.weights.resolve() in output.parents or any(path == output or output in path.parents for path in source_files.values()): raise ValueError('output overlaps an input')
    summary = json.loads(source_files['summary'].read_text()); ids = args.indices
    if len(ids) < 3 or len(ids) > 5 or ids != sorted(set(ids)) or summary.get('startFrame') not in ids: raise ValueError('provide 3–5 distinct ordered frame indices including diagnostic start')
    extra = summary.get('extraFrameIndices')
    if not isinstance(extra, list) or not extra or any(type(i) is not int or i < 0 for i in extra) or len(set(extra)) != len(extra) or set(ids) & set(extra): raise ValueError('extra validation frames must be distinct and outside DA3 inputs')
    tracks = summary.get('tracks')
    if not isinstance(tracks, list): raise ValueError('missing tracks')
    for track in tracks:
        for view in track.get('additionalViews', []):
            if view.get('frameIndex') not in extra: raise ValueError('track view does not match advertised held-out frames')
    hashes = {k:digest(v) for k,v in source_files.items()}; output.mkdir(parents=True, exist_ok=False)
    reports, seconds = {}, {}; env = os.environ.copy(); env.update({'HF_HUB_OFFLINE':'1', 'TRANSFORMERS_OFFLINE':'1'}); env.setdefault('OMP_NUM_THREADS','2')
    script = Path(__file__).with_name('compare.py')
    for res in RESOLUTIONS:
        folder = output / str(res)
        cmd = [sys.executable, str(script), '--scan-dir', str(scan), '--summary', str(source_files['summary']), '--da2-depth', str(source_files['da2Depth']), '--weights', str(args.weights.resolve()), '--indices', *map(str, ids), '--resolution', str(res), '--output-dir', str(folder)]
        t = time.monotonic(); completed = runner(cmd, text=True, capture_output=True, env=env, check=False); seconds[res] = time.monotonic()-t
        (output / f'{res}.log').write_text('STDOUT\n'+completed.stdout+'\nSTDERR\n'+completed.stderr)
        if completed.returncode: raise RuntimeError(f'{res} run failed; see {output / (str(res)+".log")}')
        reports[res] = json.loads((folder/'comparison.json').read_text())
        if not (folder/'da3-depth.npz').is_file(): raise RuntimeError(f'{res} depth output missing')
        if {k:digest(v) for k,v in source_files.items()} != hashes: raise RuntimeError('input changed during experiment; outputs retained but comparison refused')
    result = summarize(reports, ids, extra, hashes, seconds)
    (output/'resolution-comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--scan-dir',type=Path,required=True); p.add_argument('--summary',type=Path,required=True)
    p.add_argument('--da2-depth',type=Path,required=True); p.add_argument('--weights',type=Path,required=True)
    p.add_argument('--indices',type=int,nargs='+',required=True); p.add_argument('--output-dir',type=Path,required=True)
    args = p.parse_args()
    try: print(json.dumps(run(args),ensure_ascii=False))
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc: p.exit(1, f'comparison failed: {exc}\n')


if __name__ == '__main__': main()
