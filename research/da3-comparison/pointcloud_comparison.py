#!/usr/bin/env python3
"""Create same-frame DA2/DA3 unfiltered point clouds and fixed-view plots."""
import argparse
import json
from pathlib import Path
import sys

import cv2
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from m3l_backend.trajectory_diagnostic import _decode, _probe


def world_points(depth, K, extrinsic):
    """Axial depth in OpenCV camera; E maps ARKit world to camera."""
    h, w = depth.shape
    yy, xx = np.indices((h, w))
    rays = np.linalg.inv(K) @ np.stack([xx.ravel(), yy.ravel(), np.ones(h*w)])
    cam = rays * depth.reshape(1, -1)
    r, t = extrinsic[:3,:3], extrinsic[:3,3]
    return ((r.T @ (cam - t[:, None])).T).astype(np.float32)


def write_ply(path, xyz, rgb):
    vertex = np.empty(len(xyz), dtype=[('x','<f4'),('y','<f4'),('z','<f4'),('red','u1'),('green','u1'),('blue','u1')])
    for i, k in enumerate(('x','y','z')): vertex[k] = xyz[:,i]
    for i, k in enumerate(('red','green','blue')): vertex[k] = rgb[:,i]
    with path.open('xb') as f:
        f.write(('ply\nformat binary_little_endian 1.0\n' + f'element vertex {len(vertex)}\n' + 'property float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n').encode('ascii'))
        vertex.tofile(f)


def figure(path, clouds, center, extent, coloring):
    fig, ax = plt.subplots(2, 2, figsize=(16, 11), facecolor='#101820')
    colors = np.array([[255,100,95],[91,210,130],[105,160,255]], np.uint8)
    for row, name in enumerate(('DA2', 'DA3')):
        xyz, rgb, frame = clouds[name]
        color = rgb if coloring == 'rgb' else colors[frame]
        for col, vertical in enumerate((1,2)):
            a = ax[row,col]; a.set_facecolor('#101820')
            # Keep the same world axes, crop, size and draw order for both models.
            inside=np.all(np.abs(xyz-center)<=extent/2,axis=1)
            a.scatter(xyz[inside,0],xyz[inside,vertical],s=.12,c=color[inside]/255.,linewidths=0,rasterized=True)
            a.set_xlim(center[0]-extent/2,center[0]+extent/2)
            a.set_ylim(center[vertical]-extent/2,center[vertical]+extent/2)
            a.set_aspect('equal'); a.grid(color='#53616a',alpha=.25)
            a.tick_params(colors='#cbd5df'); a.set_xlabel('world X (m)',color='#cbd5df')
            a.set_ylabel('world '+('Y' if vertical==1 else 'Z')+' (m)',color='#cbd5df')
            a.set_title(f'{name}  '+('SIDE X/Y' if vertical==1 else 'TOP X/Z')+f'  ({inside.sum():,} points shown)',color='white',loc='left')
            for spine in a.spines.values(): spine.set_color('#53616a')
    title='DA2 vs DA3: same 3 frames, same sensor poses, raw unfiltered points'
    if coloring=='frames': title+=' | Frame 678 red / 718 green / 758 blue'
    fig.suptitle(title,color='white',fontsize=15)
    fig.text(.5,.94,f'Common fixed 3D crop {extent:.2f} m | No ICP, filtering or ground-truth validation | DA3 pose-aligned scale',ha='center',color='#e8c177',fontsize=10)
    fig.tight_layout(rect=(0,0,1,.92)); fig.savefig(path,dpi=130,facecolor=fig.get_facecolor()); plt.close(fig)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--scan-dir',required=True,type=Path); p.add_argument('--da3-npz',required=True,type=Path)
    p.add_argument('--da2-depth',required=True,nargs=3,type=Path); p.add_argument('--center',nargs=3,type=float,required=True)
    p.add_argument('--out',required=True,type=Path); a=p.parse_args()
    scan=a.scan_dir.resolve(); out=a.out.resolve()
    if out.exists() or scan in out.parents: p.error('output must be new and outside scan')
    metadata=json.loads((scan/'frame_metadata.json').read_text()); frames=metadata['frames']
    if tuple(metadata.get(k) for k in ('schemaVersion','coordinateSystem','imageCoordinates','matrixLayout')) != (1,'arkit-world-y-up-meters','captured-image-pixels','row-major'): raise ValueError('unsupported coordinates')
    z=np.load(a.da3_npz,allow_pickle=False); ids=z['frame_indices'].tolist(); depth3=z['depth']; K3=z['intrinsics']; E3=z['extrinsics']
    if len(ids)!=3 or depth3.ndim!=3 or len(depth3)!=3: raise ValueError('expected exactly three frames')
    w,h,pts=_probe(scan/'video.mp4'); H,W=depth3.shape[1:]; Q=np.diag([1.,-1.,-1.]); clouds={'DA2':[], 'DA3':[]}
    images=_decode(scan/'video.mp4',ids,w,h)
    for i,idx in enumerate(ids):
        f=frames[idx]
        if f['trackingState']!='normal' or abs(pts[idx]-f['videoTime'])>.002 or (f['imageWidth'],f['imageHeight'])!=(w,h): raise ValueError('metadata mismatch')
        T=np.asarray(f['cameraToWorld']); E=np.column_stack((Q@T[:3,:3].T, -Q@T[:3,:3].T@T[:3,3])); K=np.diag([W/w,H/h,1.])@np.asarray(f['intrinsics'])
        if not np.allclose(K,K3[i],atol=1.,rtol=.001) or not np.allclose(E,E3[i],atol=1e-3,rtol=1e-3): raise ValueError('DA3 output camera differs from input')
        d2=np.load(a.da2_depth[i],allow_pickle=False)
        if d2.shape!=(h,w): raise ValueError('DA2 depth shape mismatch')
        d2=cv2.resize(d2,(W,H),interpolation=cv2.INTER_LINEAR)
        rgb=cv2.cvtColor(cv2.resize(images[i],(W,H),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2RGB).reshape(-1,3)
        for name,depth in [('DA2',d2),('DA3',depth3[i])]:
            valid=(np.isfinite(depth.ravel()) & (depth.ravel()>.05) & (depth.ravel()<20))
            xyz=world_points(depth,K,E); clouds[name].append((xyz[valid],rgb[valid],np.full(valid.sum(),i,np.uint8)))
    clouds={k:tuple(np.concatenate([v[j] for v in items]) for j in range(3)) for k,items in clouds.items()}
    out.mkdir(parents=True,exist_ok=False)
    for name,(xyz,rgb,_) in clouds.items(): write_ply(out/(name.lower()+'.ply'),xyz,rgb)
    for extent,label in [(2.7,'overview'),(.8,'bottle_closeup')]:
        for mode in ('rgb','frames'): figure(out/(label+'_'+mode+'.png'),clouds,np.asarray(a.center),extent,mode)
    stats={'frameIndices':ids,'networkResolution':[H,W],'validPointCount':{k:len(v[0]) for k,v in clouds.items()},'centerWorldMeters':a.center,'views':['XY','XZ'],'limits':['Same three frames, sensor poses, sampled pixels and world axes.', 'DA3 alignment to input poses is not proven metric truth.', 'No registration, filtering, mesh, segmentation or independent size validation.', 'Projected plots overdraw overlapping points; color-by-frame is visualization, not accuracy.', 'DA2 depth files must correspond to the specified frames; provenance cannot be verified from NPY.']}
    (out/'manifest.json').write_text(json.dumps(stats,indent=2)+'\n')
    print(json.dumps(stats))

if __name__=='__main__': main()
