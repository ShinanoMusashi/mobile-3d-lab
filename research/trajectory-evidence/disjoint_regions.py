"""Scene-specific disjoint-time, per-region depth-scale experiment.

Never modifies input or writes dense point clouds. See README for limitations.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path
import cv2
import numpy as np
S = PRE = R = None
meta = []
Q = np.diag([1.0, -1.0, -1.0])

def collect(indices):
    expression = 'select=' + '+'.join((f'eq(n\\,{i})' for i in indices))
    args = ['ffmpeg', '-v', 'error', '-noautorotate', '-i', str(S / 'video.mp4'), '-vf', expression, '-fps_mode', 'passthrough', '-pix_fmt', 'bgr24', '-f', 'rawvideo', '-']
    out = subprocess.check_output(args)
    a = np.frombuffer(out, np.uint8)
    if a.size != len(indices) * 1440 * 1920 * 3:
        raise ValueError('unexpected video frames')
    return a.reshape(len(indices), 1440, 1920, 3)

def compute_track(name, indices, im, phase):
    # The old tracks define a scene-specific ROI only; they are not new matches.
    ref = json.loads((PRE / f'{name}_tracks.json').read_text())
    mask = np.zeros((1440, 1920), np.uint8)
    if phase == 'train':
        poly = np.array(ref['roi_polygon_pixels'], np.int32)
    else:
        p = np.array([x['targetPixel'] for x in ref['items'] if x['geometryCandidate']], np.float32)
        poly = cv2.convexHull(p).reshape(-1, 2).astype(np.int32)
    cv2.fillPoly(mask, [poly], 255)
    mask = cv2.erode(mask, np.ones((7, 7), np.uint8))
    gs = [cv2.cvtColor(a, cv2.COLOR_BGR2GRAY) for a in im]
    pts = cv2.goodFeaturesToTrack(gs[0], maxCorners=200, qualityLevel=0.006, minDistance=5, mask=mask, blockSize=5)
    if pts is None:
        return ([], poly)
    orig = pts[:, 0].copy()
    cur = pts
    ids = np.arange(len(pts))
    for i in range(1, len(gs)):
        fw, st, _ = cv2.calcOpticalFlowPyrLK(gs[i - 1], gs[i], cur, None, winSize=(21, 21), maxLevel=3)
        bw, sb, _ = cv2.calcOpticalFlowPyrLK(gs[i], gs[i - 1], fw, None, winSize=(21, 21), maxLevel=3)
        fb = np.linalg.norm((bw - cur)[:, 0], axis=1)
        ok = (st[:, 0] > 0) & (sb[:, 0] > 0) & (fb < 0.7)
        ids = ids[ok]
        cur = fw[ok]
        if not len(ids):
            return ([], poly)
    a = orig[ids].astype(float)
    b = cur[:, 0].astype(float)
    K1, K2 = [np.array(meta[j]['intrinsics']) for j in (indices[0], indices[-1])]
    T1, T2 = [np.array(meta[j]['cameraToWorld']) for j in (indices[0], indices[-1])]
    RR = Q @ T2[:3, :3].T @ T1[:3, :3] @ Q
    tt = Q @ T2[:3, :3].T @ (T1[:3, 3] - T2[:3, 3])
    sk = np.array([[0, -tt[2], tt[1]], [tt[2], 0, -tt[0]], [-tt[1], tt[0], 0]])
    F = np.linalg.inv(K2).T @ sk @ RR @ np.linalg.inv(K1)
    P1 = K1 @ np.c_[np.eye(3), np.zeros(3)]
    P2 = K2 @ np.c_[RR, tt]
    ah = np.c_[a, np.ones(len(a))]
    bh = np.c_[b, np.ones(len(b))]
    l2 = (F @ ah.T).T
    l1 = (F.T @ bh.T).T
    epi = np.abs(np.sum(bh * l2, axis=1)) / np.sqrt(l1[:, 0] ** 2 + l1[:, 1] ** 2 + l2[:, 0] ** 2 + l2[:, 1] ** 2)
    Xh = cv2.triangulatePoints(P1, P2, a.T, b.T)
    X = Xh[:3] / Xh[3]
    X2 = RR @ X + tt[:, None]

    def pp(K, x):
        uv = K @ x
        return (uv[:2] / uv[2]).T
    repro = np.maximum(np.linalg.norm(pp(K1, X) - a, axis=1), np.linalg.norm(pp(K2, X2) - b, axis=1))
    rays1 = T1[:3, :3] @ Q @ np.linalg.solve(K1, ah.T)
    rays2 = T2[:3, :3] @ Q @ np.linalg.solve(K2, bh.T)
    rays1 /= np.linalg.norm(rays1, axis=0)
    rays2 /= np.linalg.norm(rays2, axis=0)
    ang = np.degrees(np.arccos(np.clip(np.sum(rays1 * rays2, axis=0), -1, 1)))
    # These are exploratory 3 px gates, not correctness or reflection labels.
    good = np.isfinite(epi) & np.isfinite(repro) & (epi < 3) & (repro < 3) & (X[2] > 0.05) & (X2[2] > 0.05) & (ang > 1) & (b[:, 0] > 0) & (b[:, 0] < 1920) & (b[:, 1] > 0) & (b[:, 1] < 1440)
    rows = [{'src': a[i].tolist(), 'dst': b[i].tolist(), 'z': float(X[2, i]), 'epi': float(epi[i]), 'reprojection': float(repro[i]), 'parallax': float(ang[i])} for i in range(len(a)) if good[i]]
    canvas = np.concatenate([cv2.resize(im[0], (960, 720)), cv2.resize(im[-1], (960, 720))], axis=1)
    for row in rows:
        x = tuple(np.round(np.array(row['src']) / 2).astype(int))
        y = tuple(np.round(np.array(row['dst']) / 2 + np.array([960, 0])).astype(int))
        cv2.line(canvas, x, y, (0, 200, 0), 1)
        cv2.circle(canvas, x, 2, (0, 0, 255), -1)
        cv2.circle(canvas, y, 2, (0, 0, 255), -1)
    cv2.rectangle(canvas, (0, 0), (1919, 35), (0, 0, 0), -1)
    cv2.putText(canvas, 'Geometry candidates only: not verified correspondences', (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    if not cv2.imwrite(str(R / f'{phase}_{name}.jpg'), canvas):
        raise OSError('could not write candidate preview')
    print(phase, name, 'seed', len(orig), 'survived', len(a), 'candidate', len(rows), flush=True)
    return (rows, poly)

def metric(rows, depth, scale, src, dst):
    K1, K2 = [np.array(meta[j]['intrinsics']) for j in (src, dst)]
    T1, T2 = [np.array(meta[j]['cameraToWorld']) for j in (src, dst)]
    errs = []
    diff = []
    for r in rows:
        x, y = np.round(r['src']).astype(int)
        patch = depth[y - 2:y + 3, x - 2:x + 3]
        patch = patch[np.isfinite(patch) & (patch > 0.05) & (patch < 20)]
        if not len(patch):
            continue
        d = float(np.median(patch)) * scale
        camera = np.linalg.solve(K1, np.array([*r['src'], 1])) * d
        world = T1[:3, :3] @ Q @ camera + T1[:3, 3]
        cam = Q @ T2[:3, :3].T @ (world - T2[:3, 3])
        uv = K2 @ cam
        if cam[2] <= 0:
            continue
        errs.append(float(np.linalg.norm(uv[:2] / uv[2] - r['dst'])))
        diff.append(abs(d - r['z']))
    return {'n': len(errs), 'median_px': float(np.median(errs)) if errs else None, 'p90_px': float(np.quantile(errs, 0.9)) if errs else None, 'median_axial_difference_m': float(np.median(diff)) if errs else None}
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase', nargs='?', choices=('train', 'evaluate'))
parser.add_argument('--test', action='store_true', help='run synthetic projection test without private inputs')
parser.add_argument('--scan-dir', type=Path, help='directory with video.mp4 and frame_metadata.json')
parser.add_argument('--tracks-dir', type=Path, help='directory of earlier part tracks used only to choose ROIs')
parser.add_argument('--depth-file', type=Path, help='raw axial depth .npy for frame 678 (train) or 758 (evaluate)')
parser.add_argument('--output-dir', type=Path, help='new, nonexisting output directory outside inputs')
parser.add_argument('--train-report', type=Path, help='frozen train.json (required for evaluate)')
parser.add_argument('--background-scale', type=float, help='optional independently frozen baseline')
args = parser.parse_args()
if args.test:
    k = [[100.0, 0, 50], [0, 100.0, 50], [0, 0, 1.0]]
    a = np.eye(4)
    b = np.eye(4)
    b[0, 3] = 0.2
    src = {'intrinsics': k, 'cameraToWorld': a.tolist()}
    dst = {'intrinsics': k, 'cameraToWorld': b.tolist()}
    rows = [{'src': [50.0, 50.0], 'dst': [40.0, 50.0], 'z': 2.0}]
    meta.extend([src, dst])
    result = metric(rows, np.full((101, 101), 4.0), 0.5, 0, 1)
    assert result['n'] == 1 and result['median_px'] < 1e-08 and (result['median_axial_difference_m'] < 1e-08)
    print('projection and axial depth synthetic test passed')
    sys.exit(0)
if not args.phase or not all((args.scan_dir, args.tracks_dir, args.depth_file, args.output_dir)):
    parser.error('phase, --scan-dir, --tracks-dir, --depth-file and --output-dir are required')
if args.phase == 'evaluate' and (not args.train_report or args.background_scale is None):
    parser.error('evaluate requires --train-report and --background-scale')
if args.background_scale is not None and (not np.isfinite(args.background_scale) or args.background_scale <= 0):
    parser.error('--background-scale must be finite and positive')
S = args.scan_dir.resolve()
PRE = args.tracks_dir.resolve()
R = args.output_dir.resolve()
if any((R == p or R.is_relative_to(p) for p in (S, PRE))):
    parser.error('output must be outside scan and track input directories')
if R.exists():
    raise FileExistsError('refusing to overwrite an existing output directory')
metadata = json.loads((S / 'frame_metadata.json').read_text())
if (metadata.get('schemaVersion'), metadata.get('coordinateSystem'), metadata.get('imageCoordinates'), metadata.get('matrixLayout')) != (1, 'arkit-world-y-up-meters', 'captured-image-pixels', 'row-major'):
    raise ValueError('unsupported frame metadata conventions')
meta = metadata['frames']
phase = 'train' if args.phase == 'train' else 'test'
indices = list(range(678, 719, 10)) if phase == 'train' else list(range(758, 829, 10)) + [837]
probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(S / 'video.mp4')], text=True))
pts = [float(f['best_effort_timestamp_time']) for f in probe['frames']]
if len(pts) != len(meta) or any((abs(pts[i] - meta[i]['videoTime']) > 0.002 or meta[i].get('trackingState') != 'normal' for i in indices)):
    raise ValueError('video PTS, frame count or tracking state mismatch')
for i in indices:
    f = meta[i]
    k = np.asarray(f['intrinsics'], float)
    p = np.asarray(f['cameraToWorld'], float)
    if (f['imageWidth'], f['imageHeight']) != (1920, 1440) or k.shape != (3, 3) or p.shape != (4, 4) or (not np.isfinite(k).all()) or (not np.isfinite(p).all()):
        raise ValueError('invalid frame size, intrinsics or pose')
    if k[0, 0] <= 0 or k[1, 1] <= 0 or (not np.allclose(k[2], [0, 0, 1], atol=1e-05)) or (not np.allclose(p[3], [0, 0, 0, 1], atol=1e-05)) or (not np.allclose(p[:3, :3].T @ p[:3, :3], np.eye(3), atol=0.001)) or (not np.isclose(np.linalg.det(p[:3, :3]), 1, atol=0.001)):
        raise ValueError('invalid camera intrinsics or rigid pose')
depth = np.load(args.depth_file, allow_pickle=False)
if depth.shape != (1440, 1920) or not np.issubdtype(depth.dtype, np.number):
    raise ValueError('expected full-resolution numeric axial depth')
params = {} if phase == 'train' else json.loads(args.train_report.read_text())['params']
if any((not isinstance(v, (int, float)) or not np.isfinite(v) or v <= 0 for v in params.values())):
    raise ValueError('training parameters must be finite and positive')
R.mkdir(parents=True, exist_ok=False)
images = collect(indices)
report = {'phase': phase, 'frames': indices, 'roi': 'train manual source 678; evaluation source 758 convex hull of earlier candidate endpoints; ROI selection was informed by the same recording, no marker geometry used', 'limitations': 'Tracks share poses and visual data; target ROI not independently masked, reflective/repeated textures can mis-track; no metric ground truth, 3px threshold exploratory, same video was previously explored; no inference beyond small ROI. Training and test frames differ. Background scale is an externally supplied frozen baseline.', 'regions': {}}
for n in ('label', 'cap', 'shoulder'):
    if phase == 'test' and n not in params:
        continue
    rows, poly = compute_track(n, indices, images, phase)
    if len(rows) < 10:
        report['regions'][n] = {'status': 'insufficient', 'tracks': len(rows)}
        continue
    if phase == 'train':
        ratio = []
        for r in rows:
            x, y = np.round(r['src']).astype(int)
            v = depth[y - 2:y + 3, x - 2:x + 3]
            v = v[np.isfinite(v) & (v > 0.05) & (v < 20)]
            if len(v):
                ratio.append(r['z'] / float(np.median(v)))
        if len(ratio) < 10:
            report['regions'][n] = {'status': 'insufficient_valid_depth', 'tracks': len(rows), 'ratios': len(ratio)}
            continue
        params[n] = float(np.median(ratio))
        report['regions'][n] = {'status': 'fit', 'tracks': len(rows), 'scale': params[n], 'ratio_p10_p90': np.quantile(ratio, [0.1, 0.9]).tolist()}
    else:
        report['regions'][n] = {'status': 'experimental', 'tracks': len(rows), 'scale_from_678': params[n], 'raw': metric(rows, depth, 1, indices[0], indices[-1]), 'background_previous': metric(rows, depth, args.background_scale, indices[0], indices[-1]), 'per_region_train': metric(rows, depth, params[n], indices[0], indices[-1])}
report['params'] = params
(R / f'{phase}.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
