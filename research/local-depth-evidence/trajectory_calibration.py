#!/usr/bin/env python3
"""Offline diagnostic of a *local* depth scale; never changes a point cloud."""
import argparse
import ast
import json
import math
import os
import struct
from collections import Counter
from statistics import median


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def need(cond, message):
    if not cond:
        raise ValueError(message)


def vector(x, n, label):
    need(isinstance(x, list) and len(x) == n and all(finite(t) for t in x), f'invalid {label}')
    return [float(t) for t in x]


def mat(x, rows, cols, label):
    need(isinstance(x, list) and len(x) == rows, f'invalid {label}')
    return [vector(row, cols, label) for row in x]


def mv(m, v):
    return [sum(a * b for a, b in zip(row, v)) for row in m]


def inverse3(a):
    x = [row[:] + [float(i == j) for j in range(3)] for i, row in enumerate(a)]
    for j in range(3):
        k = max(range(j, 3), key=lambda i: abs(x[i][j]))
        need(abs(x[k][j]) > 1e-10, 'singular intrinsics')
        x[j], x[k] = x[k], x[j]
        d = x[j][j]
        x[j] = [v / d for v in x[j]]
        for i in range(3):
            if i != j:
                d = x[i][j]
                x[i] = [a - d * b for a, b in zip(x[i], x[j])]
    return [r[3:] for r in x]


def read_depth(path):
    # Deliberately accept only plain, two-dimensional NPY float arrays. No pickle.
    need(os.path.getsize(path) <= 256 * 1024 * 1024, 'depth file too large')
    with open(path, 'rb') as f:
        data = f.read()
    need(data[:6] == b'\x93NUMPY' and len(data) >= 10, 'invalid NPY signature')
    major = data[6]
    need(major in (1, 2, 3) and data[7] == 0, 'unsupported NPY version')
    n = 2 if major == 1 else 4
    header_len = int.from_bytes(data[8:8+n], 'little')
    offset = 8+n+header_len
    need(offset <= len(data) and header_len <= 65536, 'invalid NPY header length')
    header = ast.literal_eval(data[8+n:offset].decode('utf-8' if major == 3 else 'latin1').strip())
    need(isinstance(header, dict) and set(header) == {'descr','fortran_order','shape'}, 'invalid NPY header')
    shape = header['shape']; descr = header['descr']
    need(header['fortran_order'] is False and isinstance(shape, tuple) and len(shape) == 2 and all(type(v) is int and 0 < v <= 20000 for v in shape), 'expected C-contiguous 2-D depth')
    need(descr in ('<f4', '>f4', '<f8', '>f8', '=f4', '=f8', '|f4', '|f8'), 'expected float32 or float64 NPY')
    size = int(descr[-1]); need(len(data) == offset + shape[0] * shape[1] * size, 'depth file length mismatch')
    prefix = descr[0] if descr[0] in '<>' else '='
    fmt = prefix + ('f' if size == 4 else 'd')
    def sample(x, y):
        # Round-to-nearest integer pixel; no interpolation across boundaries.
        ix, iy = int(math.floor(x+0.5)), int(math.floor(y+0.5))
        if not (0 <= ix < shape[1] and 0 <= iy < shape[0]):
            return None
        val = struct.unpack_from(fmt, data, offset + (iy*shape[1]+ix)*size)[0]
        return val if math.isfinite(val) and val > 0 else None
    return shape, sample


def camera(frame):
    need(isinstance(frame, dict) and frame.get('trackingState') == 'normal', 'frame tracking is not normal')
    w,h = frame.get('imageWidth'),frame.get('imageHeight')
    need(type(w) is int and type(h) is int and 0 < w <= 20000 and 0 < h <= 20000 and finite(frame.get('videoTime')), 'invalid frame dimensions/time')
    k = mat(frame.get('intrinsics'), 3, 3, 'intrinsics'); ki = inverse3(k)
    need(k[0][0] > 0 and k[1][1] > 0 and all(abs(k[2][i]-v)<1e-6 for i,v in enumerate([0,0,1])), 'invalid camera intrinsics')
    t = mat(frame.get('cameraToWorld'),4,4,'cameraToWorld')
    need(all(abs(t[3][i]-v)<1e-5 for i,v in enumerate([0,0,0,1])), 'invalid homogeneous transform')
    r=[row[:3] for row in t[:3]]
    for i in range(3):
        for j in range(3):
            need(abs(sum(r[k][i]*r[k][j] for k in range(3))-(i==j)) < 1e-3, 'camera rotation not orthonormal')
    det = (r[0][0]*(r[1][1]*r[2][2]-r[1][2]*r[2][1])-r[0][1]*(r[1][0]*r[2][2]-r[1][2]*r[2][0])+r[0][2]*(r[1][0]*r[2][1]-r[1][1]*r[2][0]))
    need(abs(det-1)<1e-3, 'camera rotation is not proper')
    return {'w':w, 'h':h, 'K':k, 'Ki':ki, 'R':r, 't':[t[i][3] for i in range(3)]}


def point_inside(point, poly):
    x,y=point; inside=False
    for a,b in zip(poly,poly[1:]+poly[:1]):
        cross=(x-a[0])*(b[1]-a[1])-(y-a[1])*(b[0]-a[0])
        if abs(cross)<1e-8 and min(a[0],b[0])<=x<=max(a[0],b[0]) and min(a[1],b[1])<=y<=max(a[1],b[1]): return True
        if (a[1]>y)!=(b[1]>y) and x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]: inside=not inside
    return inside


def project(source, target, p, depth):
    ray=mv(source['Ki'],[p[0],p[1],1]); need(abs(ray[2]) > 1e-12, 'invalid ray')
    cam=[v*depth/ray[2] for v in ray]; ar=[cam[0],-cam[1],-cam[2]]
    world=[v+t for v,t in zip(mv(source['R'],ar),source['t'])]
    diff=[v-t for v,t in zip(world,target['t'])]; r=target['R']
    target_ar=[sum(r[j][i]*diff[j] for j in range(3)) for i in range(3)]
    xyz=[target_ar[0],-target_ar[1],-target_ar[2]]
    if xyz[2]<=0 or not all(math.isfinite(v) for v in xyz): return None
    projected=mv(target['K'],xyz)
    if abs(projected[2])<1e-12: return None
    q=[projected[0]/projected[2],projected[1]/projected[2]]
    return q if all(math.isfinite(v) for v in q) and 0 <= q[0] < target['w'] and 0 <= q[1] < target['h'] else None


def percentile(v,p):
    v=sorted(v); x=(len(v)-1)*p; i=int(x); t=x-i
    return v[i]*(1-t)+v[min(i+1,len(v)-1)]*t


def evaluate(summary, metadata, shape, depth_at):
    need(isinstance(summary,dict) and isinstance(metadata,dict), 'expected JSON objects')
    for key, value in [('schemaVersion',1),('coordinateSystem','arkit-world-y-up-meters'),('imageCoordinates','captured-image-pixels'),('matrixLayout','row-major')]:
        need(metadata.get(key)==value, f'unsupported metadata {key}')
    frames=metadata.get('frames'); need(isinstance(frames,list) and frames, 'missing frames')
    start,end=summary.get('startFrame'),summary.get('endFrame')
    need(type(start) is int and type(end) is int and 0<=start<end<len(frames), 'invalid frame indices')
    source=camera(frames[start]); camera(frames[end]); need(shape==(source['h'],source['w']), 'depth shape does not match source frame')
    rawpoly=summary.get('polygonPixels'); need(isinstance(rawpoly,list) and 3<=len(rawpoly)<=100, 'invalid ROI polygon')
    poly=[vector(p,2,'polygon point') for p in rawpoly]
    need(all(0<=p[0]<source['w'] and 0<=p[1]<source['h'] for p in poly), 'polygon outside source image')
    xmin=min(p[0] for p in poly); xmax=max(p[0] for p in poly); ymin=min(p[1] for p in poly); ymax=max(p[1] for p in poly)
    need(xmax>xmin and ymax>ymin and abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(poly,poly[1:]+poly[:1])))>=32, 'degenerate polygon')
    tracks=summary.get('tracks'); need(isinstance(tracks,list) and len(tracks)<=10000, 'invalid tracks')
    cameras={start:source}; counts=Counter(); rows=[]; seen_points=set()
    for track_index, track in enumerate(tracks):
        need(isinstance(track,dict), 'invalid track')
        if track.get('geometricCandidate') is not True: counts['nonCandidate']+=1; continue
        p=vector(track.get('sourcePixel'),2,'source pixel')
        need(0<=p[0]<source['w'] and 0<=p[1]<source['h'] and point_inside(p,poly), 'source point outside ROI')
        need(tuple(p) not in seen_points, 'duplicate source point')
        seen_points.add(tuple(p))
        geo=track.get('geometry'); need(isinstance(geo,dict), 'missing geometry')
        z=geo.get('sourceAxialDepthMeters'); angle=geo.get('parallaxDegrees')
        if geo.get('positiveDepth') is not True or not finite(z) or z<=0 or not finite(angle) or angle<=0:
            counts['invalidTriangulation']+=1; continue
        d=depth_at(*p)
        if d is None: counts['invalidModelDepth']+=1; continue
        block=(int(p[0]>=((xmin+xmax)/2)),int(p[1]>=((ymin+ymax)/2)))
        views=track.get('additionalViews'); need(isinstance(views,list), 'missing additional views')
        viewlist=[]; seen=set()
        for v in views:
            need(isinstance(v,dict) and type(v.get('frameIndex')) is int, 'invalid extra view')
            idx=v['frameIndex']; need(0<=idx<len(frames) and idx not in (start,end) and idx not in seen, 'invalid/duplicate extra frame index'); seen.add(idx)
            if v.get('valid') is not True: continue
            if idx not in cameras: cameras[idx]=camera(frames[idx])
            target=cameras[idx]; obs=vector(v.get('observedPixel'),2,'observedPixel')
            need(0<=obs[0]<target['w'] and 0<=obs[1]<target['h'], 'observed pixel outside image')
            viewlist.append((idx,obs))
        rows.append({'trackIndex':track_index,'point':p,'z':float(z),'depth':d,'block':block,'views':viewlist})
    train=[r for r in rows if r['block'][0]==r['block'][1]]
    test=[r for r in rows if r['block'][0]!=r['block'][1]]
    report={'status':'insufficient_evidence','method':'2x2 spatial blocks; diagonal blocks fit; other blocks held out', 'startFrame':start,'endFrame':end,'trainTrackCount':len(train),'heldOutTrackCount':len(test),'trainBlockCount':len({r['block'] for r in train}),'heldOutBlockCount':len({r['block'] for r in test}),'skipCounts':dict(counts),'limitations':['Depth NPY provenance, source frame, axial convention, and metric scale cannot be verified from its bytes.', 'Additional-view tracks and poses are consistency checks, not independent ground truth.', 'Out-of-frame projections are not assigned an error; occlusion is not resolved.', 'A local scale does not validate or calibrate the rest of the image or any point cloud.']}
    if len(train)<4 or len(test)<4 or report['trainBlockCount']<2 or report['heldOutBlockCount']<2:
        report['reason']='need at least four tracks and both blocks in each split'; return report
    scale=median([r['z']/r['depth'] for r in train]); need(finite(scale) and scale>0, 'invalid fitted scale')
    report['candidateScale']=scale
    raw=[]; corrected=[]; tested=0; supported=set(); bytrack=set(); raw_observations=[]
    for j,row in enumerate(test):
        for idx,obs in row['views']:
            tested+=1; target=cameras[idx]
            a=project(source,target,row['point'],row['depth']); b=project(source,target,row['point'],row['depth']*scale)
            if a is not None: raw_observations.append({'trackIndex':row['trackIndex'],'frameIndex':idx,'errorPx':math.dist(a,obs)})
            if a is None or b is None: continue
            raw.append(math.dist(a,obs)); corrected.append(math.dist(b,obs)); supported.add(idx); bytrack.add(j)
    report['unscaledExtraViewErrors']=raw_observations
    report.update({'heldOutValidViewObservations':tested,'pairedProjectedObservations':len(raw),'pairedHeldOutTracks':len(bytrack),'pairedExtraFrames':sorted(supported)})
    if len(raw)<4 or len(bytrack)<4 or len(supported)<1:
        report['reason']='insufficient held-out extra-view projections'; return report
    report['rawReprojectionPx']={'median':median(raw),'p90':percentile(raw,.9)}
    report['scaledReprojectionPx']={'median':median(corrected),'p90':percentile(corrected,.9)}
    report['status']='experimental_comparison_only'; report['reason']='not automatically applied; verify on independent measurements'
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--summary',required=True); p.add_argument('--metadata',required=True); p.add_argument('--depth',required=True); p.add_argument('--output',required=True)
    a=p.parse_args()
    with open(a.summary) as f: summary=json.load(f)
    with open(a.metadata) as f: metadata=json.load(f)
    shape,sample=read_depth(a.depth); report=evaluate(summary,metadata,shape,sample)
    with open(a.output,'x') as f: json.dump(report,f,indent=2,ensure_ascii=False,allow_nan=False); f.write('\n')
    print(report['status'])

if __name__=='__main__': main()
