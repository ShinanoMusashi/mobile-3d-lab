"""User-selected ROI trajectory evidence, not an object detector or 3-D truth."""
from __future__ import annotations
import json
import math
import subprocess
from pathlib import Path
import cv2
import numpy as np

MAX_SPAN = 120
MAX_POINTS = 150
MAX_IMAGE_PIXELS = 4_000_000
_Q = np.diag([1.0, -1.0, -1.0])


def _validate_polygon(polygon, width, height):
    if not isinstance(polygon, list) or not 3 <= len(polygon) <= 64:
        raise ValueError('请选择至少三个、至多六十四个区域顶点。')
    if any(not isinstance(p, (list, tuple)) or len(p) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in p) or not (0 <= p[0] < width and 0 <= p[1] < height) for p in polygon):
        raise ValueError('区域顶点必须是图像内的有限像素坐标。')
    p = np.asarray(polygon, dtype=np.float64)
    p[:, 0] = np.minimum(p[:, 0], width - 1)
    p[:, 1] = np.minimum(p[:, 1], height - 1)
    area = abs(float(np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1)))) / 2
    if area < 16:
        raise ValueError('选择的区域面积太小。')
    return p


def _validate_frame(frame, width, height):
    if frame.get('trackingState') != 'normal':
        raise ValueError('所选范围存在相机跟踪不稳定的帧，请选择其他范围。')
    if (frame.get('imageWidth'), frame.get('imageHeight')) != (width, height):
        raise ValueError('视频帧与相机数据尺寸不一致。')
    k = np.asarray(frame.get('intrinsics'), dtype=float)
    pose = np.asarray(frame.get('cameraToWorld'), dtype=float)
    if k.shape != (3, 3) or pose.shape != (4, 4) or not np.isfinite(k).all() or not np.isfinite(pose).all():
        raise ValueError('相机内参或位姿无效。')
    if k[0, 0] <= 0 or k[1, 1] <= 0 or not np.allclose(k[2], [0, 0, 1], atol=1e-5):
        raise ValueError('相机内参格式不受支持。')
    r = pose[:3, :3]
    if not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-5) or not np.allclose(r.T @ r, np.eye(3), atol=1e-3) or not np.isclose(np.linalg.det(r), 1, atol=1e-3):
        raise ValueError('相机位姿不是有效的刚体变换。')
    return k, pose


def _probe(video):
    cmd = ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:frame=best_effort_timestamp_time', '-of', 'json', str(video)]
    try:
        p = subprocess.run(cmd, check=True, capture_output=True, timeout=90)
        info = json.loads(p.stdout)
        stream = info['streams'][0]
        timestamps = [float(f['best_effort_timestamp_time']) for f in info['frames']]
        return int(stream['width']), int(stream['height']), timestamps
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, ValueError, TypeError) as exc:
        raise ValueError('无法读取视频帧或时间戳，请检查 ffprobe 和视频文件。') from exc


def _decode(video, indices, width, height):
    expression = 'select=' + '+'.join(f'eq(n\\,{i})' for i in indices)
    cmd = ['ffmpeg', '-v', 'error', '-noautorotate', '-i', str(video), '-vf', expression, '-fps_mode', 'passthrough', '-pix_fmt', 'bgr24', '-f', 'rawvideo', '-']
    try:
        p = subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('视频帧提取失败，请检查 ffmpeg 和视频文件。') from exc
    arr = np.frombuffer(p.stdout, dtype=np.uint8)
    if arr.size != len(indices) * width * height * 3:
        raise ValueError('解码出的帧数量或尺寸与相机数据不符。')
    return arr.reshape(len(indices), height, width, 3)


def _geometry(a, b, k1, p1, k2, p2):
    """Return finite diagnostic measurements; no correctness assertion."""
    if len(a) == 0:
        return []
    r = _Q @ p2[:3, :3].T @ p1[:3, :3] @ _Q
    t = _Q @ p2[:3, :3].T @ (p1[:3, 3] - p2[:3, 3])
    if float(np.linalg.norm(t)) < 0.01:
        return [None] * len(a)
    skew = np.array([[0., -t[2], t[1]], [t[2], 0., -t[0]], [-t[1], t[0], 0.]])
    fundamental = np.linalg.inv(k2).T @ skew @ r @ np.linalg.inv(k1)
    ah = np.c_[a, np.ones(len(a))]; bh = np.c_[b, np.ones(len(b))]
    line2 = (fundamental @ ah.T).T; line1 = (fundamental.T @ bh.T).T
    denom = np.sqrt(line1[:, 0] ** 2 + line1[:, 1] ** 2 + line2[:, 0] ** 2 + line2[:, 1] ** 2)
    with np.errstate(divide='ignore', invalid='ignore'):
        epi = np.abs(np.sum(bh * line2, axis=1)) / denom
        P1 = k1 @ np.c_[np.eye(3), np.zeros(3)]; P2 = k2 @ np.c_[r, t]
        homo = cv2.triangulatePoints(P1, P2, a.T, b.T)
        xyz = homo[:3] / homo[3]
        xyz2 = r @ xyz + t[:, None]
        proj1 = k1 @ xyz; proj2 = k2 @ xyz2
        uv1 = (proj1[:2] / proj1[2]).T; uv2 = (proj2[:2] / proj2[2]).T
        repro = np.maximum(np.linalg.norm(uv1-a, axis=1), np.linalg.norm(uv2-b, axis=1))
        rays1 = p1[:3, :3] @ _Q @ np.linalg.solve(k1, ah.T)
        rays2 = p2[:3, :3] @ _Q @ np.linalg.solve(k2, bh.T)
        rays1 /= np.linalg.norm(rays1, axis=0); rays2 /= np.linalg.norm(rays2, axis=0)
        angle = np.degrees(np.arccos(np.clip(np.sum(rays1*rays2, axis=0), -1., 1.)))
        world = (p1[:3, :3] @ _Q @ xyz + p1[:3, 3, None]).T
    result=[]
    for i in range(len(a)):
        if not np.isfinite([epi[i], repro[i], angle[i], xyz[2, i], xyz2[2, i], *world[i]]).all():
            result.append(None)
            continue
        result.append({'epipolarPx': float(epi[i]), 'endpointReprojectionPx': float(repro[i]), 'parallaxDegrees': float(angle[i]), 'positiveDepth': bool(xyz[2, i] > 0.05 and xyz2[2, i] > 0.05), 'sourceAxialDepthMeters': float(xyz[2, i]), 'worldXYZ': [float(x) for x in world[i]]})
    return result


def _extra_view(source, target, points, geometries, frame, index, width, height):
    if not len(points):
        return []
    forward, st, _ = cv2.calcOpticalFlowPyrLK(source, target, points.reshape(-1,1,2).astype(np.float32), None, winSize=(21,21), maxLevel=3)
    if forward is None or st is None:
        return [{'frameIndex': index, 'valid': False, 'reason': '额外帧无法追踪'} for _ in points]
    back, sb, _ = cv2.calcOpticalFlowPyrLK(target, source, forward, None, winSize=(21,21), maxLevel=3)
    if back is None or sb is None:
        return [{'frameIndex': index, 'valid': False, 'reason': '额外帧无法反向追踪'} for _ in points]
    k, pose = _validate_frame(frame, width, height)
    fb = np.linalg.norm(back[:,0,:] - points, axis=1)
    entries=[]
    for i, g in enumerate(geometries):
        pt=forward[i,0,:]
        valid=bool(st[i,0] and sb[i,0] and np.isfinite(fb[i]) and fb[i]<0.7 and np.isfinite(pt).all() and 0<=pt[0]<width and 0<=pt[1]<height)
        if not valid or g is None or not g['positiveDepth']:
            entries.append({'frameIndex':index,'valid':False,'reason':'追踪或几何证据不足'})
            continue
        cam=_Q @ pose[:3,:3].T @ (np.asarray(g['worldXYZ'])-pose[:3,3]); proj=k@cam
        if cam[2]<=0.05 or not np.isfinite(proj).all():
            entries.append({'frameIndex':index,'valid':False,'reason':'投影不可见'})
            continue
        uv = proj[:2] / proj[2]
        if not np.isfinite(uv).all() or not (0 <= uv[0] < width and 0 <= uv[1] < height):
            entries.append({'frameIndex':index,'valid':False,'reason':'投影超出画面'})
            continue
        error=float(np.linalg.norm(uv-pt))
        entries.append({'frameIndex':index,'valid':True,'reprojectionErrorPx':error,'forwardBackwardPx':float(fb[i]),'observedPixel':[float(x) for x in pt]})
    return entries


def _valid_flow(forward, status, reverse_status, forward_backward, width, height):
    xy = forward[:, 0, :]
    return ((status[:, 0] == 1) & (reverse_status[:, 0] == 1)
            & np.isfinite(forward_backward) & (forward_backward < 0.7)
            & np.isfinite(xy).all(axis=1) & (xy[:, 0] >= 0) & (xy[:, 0] < width)
            & (xy[:, 1] >= 0) & (xy[:, 1] < height))


def run_diagnostic(scan_dir: Path, output_dir: Path, *, start_index: int, end_index: int, polygon: list[list[float]]) -> dict:
    scan_dir, output_dir = Path(scan_dir), Path(output_dir)
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (start_index, end_index)) or start_index < 0 or not 2 <= end_index - start_index <= MAX_SPAN:
        raise ValueError('起止帧间隔必须为 2–120 帧。')
    if not output_dir.is_dir() or any(output_dir.iterdir()):
        raise ValueError('诊断输出目录必须是新建的空目录。')
    try:
        metadata = json.loads((scan_dir/'frame_metadata.json').read_text(encoding='utf-8'))
        frames = metadata['frames']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError('缺少或无法读取逐帧相机数据。') from exc
    if (metadata.get('schemaVersion'), metadata.get('imageCoordinates'), metadata.get('matrixLayout')) != (1, 'captured-image-pixels', 'row-major') or metadata.get('coordinateSystem') not in ('arkit-world-y-up-meters', 'arcore-world-y-up-meters'):
        raise ValueError('当前相机数据格式不受支持。')
    if not isinstance(frames, list) or end_index >= len(frames):
        raise ValueError('所选帧超出视频范围。')
    n = int(math.ceil((end_index - start_index) / 10)) + 1
    indices = np.rint(np.linspace(start_index, end_index, n)).astype(int).tolist()
    width, height, timestamps = _probe(scan_dir/'video.mp4')
    if width <= 1 or height <= 1 or width * height > MAX_IMAGE_PIXELS or len(timestamps) != len(frames):
        raise ValueError('视频尺寸或帧数不受支持，或与相机数据不一致。')
    p = _validate_polygon(polygon, width, height)
    def valid_frame(i):
        f=frames[i]; _validate_frame(f, width, height)
        ft=f.get('videoTime')
        if isinstance(ft, bool) or not isinstance(ft, (int, float)) or not math.isfinite(ft) or not math.isfinite(timestamps[i]) or abs(timestamps[i] - ft) > 0.002:
            raise ValueError('视频帧和相机时间戳不一致。')
    for i in indices: valid_frame(i)
    extras=[]
    for i in (start_index-10, end_index+10):
        if 0 <= i < len(frames):
            try: valid_frame(i); extras.append(i)
            except (ValueError, TypeError): pass
    k1, pose1 = _validate_frame(frames[start_index], width, height)
    k2, pose2 = _validate_frame(frames[end_index], width, height)
    all_indices=sorted(set(indices+extras))
    all_images=_decode(scan_dir/'video.mp4', all_indices, width, height)
    image_by_idx={idx: img for idx,img in zip(all_indices,all_images)}
    images=[image_by_idx[i] for i in indices]
    gray = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in images]
    mask=np.zeros((height, width), dtype=np.uint8)
    vertices=np.rint(p).astype(np.int32)
    cv2.fillPoly(mask, [vertices], 255)
    seeds=cv2.goodFeaturesToTrack(gray[0], maxCorners=MAX_POINTS, qualityLevel=0.01, minDistance=5, mask=mask, blockSize=5)
    if seeds is None:
        initial=0; ids=np.array([], dtype=int); a=np.empty((0,2), dtype=np.float32); b=a.copy(); fbmax=np.array([], dtype=float)
    else:
        initial=len(seeds); ids=np.arange(initial); original=seeds[:, 0, :].copy(); current=seeds; fbmax=np.zeros(initial, dtype=float)
        for j in range(1, len(gray)):
            forward, st, _=cv2.calcOpticalFlowPyrLK(gray[j-1], gray[j], current, None, winSize=(21,21), maxLevel=3)
            if forward is None or st is None: ids=ids[:0]; break
            backward, sb, _=cv2.calcOpticalFlowPyrLK(gray[j], gray[j-1], forward, None, winSize=(21,21), maxLevel=3)
            if backward is None or sb is None: ids=ids[:0]; break
            fb=np.linalg.norm((backward-current)[:,0,:], axis=1)
            good=_valid_flow(forward, st, sb, fb, width, height)
            fbmax[ids[good]]=np.maximum(fbmax[ids[good]],fb[good]); ids=ids[good]; current=forward[good]
            if not len(ids): break
        a=original[ids]; b=current[:,0,:] if len(ids) else np.empty((0,2), dtype=np.float32); fbmax=fbmax[ids]
    geom=_geometry(a,b,k1,pose1,k2,pose2)
    all_views={}
    for i in extras:
        reference, pts = (gray[0], a) if i < start_index else (gray[-1], b)
        all_views[i]=_extra_view(reference, cv2.cvtColor(image_by_idx[i],cv2.COLOR_BGR2GRAY), pts, geom, frames[i], i, width, height)
    records=[]
    for i,(pt1,pt2,g) in enumerate(zip(a,b,geom)):
        candidate=bool(g is not None and g['positiveDepth'] and g['parallaxDegrees']>1 and g['epipolarPx']<2 and g['endpointReprojectionPx']<2)
        views=[all_views[v][i] for v in extras]
        records.append({'id': int(ids[i]), 'sourcePixel': [float(v) for v in pt1], 'targetPixel': [float(v) for v in pt2], 'maxForwardBackwardPx': float(fbmax[i]), 'geometry': g, 'geometricCandidate': candidate, 'additionalViews':views, 'status': 'unknown', 'reason': '没有逐帧复核的完整物体掩码；几何一致不能保证真实对应。'})
    target_width=min(960,width); scale=target_width/width; target_height=max(1,round(height*scale))
    canvas=np.hstack((cv2.resize(images[0],(target_width,target_height)), cv2.resize(images[-1],(target_width,target_height))))
    cv2.polylines(canvas,[np.rint(vertices*scale).astype(np.int32)],True,(0,255,255),2)
    for rec in records:
        x1,y1=np.rint(np.asarray(rec['sourcePixel'])*scale).astype(int); x2,y2=np.rint(np.asarray(rec['targetPixel'])*scale).astype(int); x2+=target_width
        cv2.line(canvas,(int(x1),int(y1)),(int(x2),int(y2)),(0,210,255),1,cv2.LINE_AA)
        cv2.circle(canvas,(int(x1),int(y1)),3,(0,210,255),-1);cv2.circle(canvas,(int(x2),int(y2)),3,(0,210,255),-1)
    if not cv2.imwrite(str(output_dir/'tracks.png'), canvas):
        raise RuntimeError('无法写入轨迹图。')
    summary={'schemaVersion':1,'method':'Shi-Tomasi + bidirectional pyramidal LK + pose geometry','startFrame':start_index,'endFrame':end_index,'frameIndices':indices,'extraFrameIndices':extras,'polygonPixels':p.tolist(),'polygonNormalized':(p/np.array([width-1,height-1])).tolist(),'seedCount':initial,'survivedCount':len(records),'geometryCandidateCount':sum(x['geometricCandidate'] for x in records),'baselineMeters':float(np.linalg.norm(pose1[:3,3]-pose2[:3,3])),'tracks':records,'image':'tracks.png','limitations':['人工选择区域；并非自动物体识别或分割。','所有轨迹均为未知：未经逐帧物体掩码或反光真值验证。','通过2像素几何门槛仅是候选，不表示匹配正确；未通过也不等于错误。','对极误差与同一帧对三角化误差有关；位姿、内参及运动/反光均可能造成误差。','像素坐标为原始视频传感器方向，与显示方向可能不同。','额外视角共享同一视频、纹理和位姿，不能作为独立真值；缺失额外帧时不作推断。']}
    (output_dir/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return summary
