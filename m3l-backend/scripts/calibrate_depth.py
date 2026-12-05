#!/usr/bin/env python3
"""Experimental held-out depth-scale comparison; never modifies input depth or scan.

Requires numpy, opencv-python with SIFT, ffmpeg and ffprobe. The scan must have
version-1 ARKit frame metadata and four original-resolution, unrotated depth NPYs.
The fit compares a single positive scale against identity using tracked feature
pairs, not ground-truth geometry. Independent frames + disjoint image ROIs and
SIFT screening reduce leakage but do not prove independent world features.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

# Fixed independently of the selected scan/results.
RATIO = 0.7
RANSAC_PX = 1.5
EPIPOLAR_PX = 3.0
REPROJECTION_PX = 2.0
MIN_ANGLE_DEG = 1.0
TRAIN_X_MAX = 0.45
VALID_X_MIN = 0.55
MIN_SIFT_CROSS_DISTANCE = 240.0
MIN_MATCHES = 8
PTS_TOLERANCE_S = 0.002
REQUEST_TOLERANCE_S = 0.05


def fail(message):
    raise ValueError(message)


def nearest_frames(frames, times):
    if any(not np.isfinite(t) or t < frames[0]['videoTime'] or t > frames[-1]['videoTime'] for t in times):
        fail('Requested times must lie within the recorded video times')
    indexed = [min(enumerate(frames), key=lambda item: abs(item[1]['videoTime'] - t)) for t in times]
    if any(abs(f['videoTime'] - t) > REQUEST_TOLERANCE_S for (_, f), t in zip(indexed, times)):
        fail('A requested time is more than 50ms from a metadata frame')
    if len({index for index, _ in indexed}) != len(indexed):
        fail('Train and validation must use four distinct video frames')
    if any(f['trackingState'] != 'normal' for _, f in indexed):
        fail('All four frames must have normal tracking')
    return indexed


def match_pair(features1, features2, frame1, frame2, scaled_size, expected_size):
    keys1, descriptors1 = features1
    keys2, descriptors2 = features2
    if descriptors1 is None or descriptors2 is None:
        fail('Frame has no SIFT features')
    candidates = cv2.BFMatcher().knnMatch(descriptors1, descriptors2, k=2)
    matches = [m for pair in candidates if len(pair) == 2 for m, n in [pair] if m.distance < RATIO*n.distance]
    if len(matches) < MIN_MATCHES:
        fail(f'Too few ratio-filtered feature matches: {len(matches)}')
    xy1 = np.asarray([keys1[m.queryIdx].pt for m in matches], dtype=np.float64)
    xy2 = np.asarray([keys2[m.trainIdx].pt for m in matches], dtype=np.float64)
    _, inlier = cv2.findFundamentalMat(xy1, xy2, cv2.FM_RANSAC, RANSAC_PX, 0.999)
    if inlier is None:
        fail('Visual RANSAC did not produce a model')
    inlier = inlier.ravel().astype(bool)
    matches = [m for m, ok in zip(matches, inlier) if ok]
    xy1, xy2 = xy1[inlier], xy2[inlier]
    if len(matches) < MIN_MATCHES:
        fail(f'Too few RANSAC inliers: {len(matches)}')
    ds1 = descriptors1[[m.queryIdx for m in matches]]
    ds2 = descriptors2[[m.trainIdx for m in matches]]
    height, width = expected_size
    sx, sy = scaled_size[0] / width, scaled_size[1] / height
    S = np.diag([sx, sy, 1.0])
    K1, K2 = [S @ np.asarray(f['intrinsics'], dtype=float) for f in (frame1, frame2)]
    T1, T2 = [np.asarray(f['cameraToWorld'], dtype=float) for f in (frame1, frame2)]
    if any(K.shape != (3, 3) or not np.isfinite(K).all() or K[0,0] <= 0 or K[1,1] <= 0 for K in (K1, K2)):
        fail('Invalid intrinsics')
    for T in (T1, T2):
        if T.shape != (4, 4) or not np.isfinite(T).all() or not np.allclose(T[3], [0,0,0,1], atol=1e-5) or not np.allclose(T[:3,:3].T @ T[:3,:3], np.eye(3), atol=1e-3) or not np.isclose(np.linalg.det(T[:3,:3]), 1, atol=1e-3):
            fail('Invalid rigid cameraToWorld transform')
    Q = np.diag([1., -1., -1.])
    R = Q @ T2[:3,:3].T @ T1[:3,:3] @ Q
    t = Q @ T2[:3,:3].T @ (T1[:3,3] - T2[:3,3])
    baseline = float(np.linalg.norm(t))
    if baseline < 0.01:
        fail('Baseline under 1 cm is insufficient for this experiment')
    skew = np.array([[0,-t[2],t[1]],[t[2],0,-t[0]],[-t[1],t[0],0]])
    F = np.linalg.inv(K2).T @ skew @ R @ np.linalg.inv(K1)
    h1 = np.c_[xy1, np.ones(len(xy1))]
    h2 = np.c_[xy2, np.ones(len(xy2))]
    line = (F @ h1.T).T
    with np.errstate(divide='ignore', invalid='ignore'):
        epipolar = np.abs(np.sum(h2*line, axis=1)) / np.linalg.norm(line[:,:2], axis=1)
    P1, P2 = K1 @ np.c_[np.eye(3), np.zeros(3)], K2 @ np.c_[R, t]
    h3 = cv2.triangulatePoints(P1, P2, xy1.T, xy2.T)
    with np.errstate(divide='ignore', invalid='ignore'):
        xyz = h3[:3] / h3[3]
        xyz2 = R @ xyz + t[:,None]
        def project(K, points):
            uv = K @ points
            return (uv[:2] / uv[2]).T
        repro = np.maximum(np.linalg.norm(project(K1,xyz)-xy1,axis=1), np.linalg.norm(project(K2,xyz2)-xy2,axis=1))
    rays = []
    for xy, K, T in ((xy1,K1,T1),(xy2,K2,T2)):
        rays_camera = np.linalg.solve(K, np.c_[xy,np.ones(len(xy))].T)
        rays_world = T[:3,:3] @ Q @ rays_camera
        rays_world /= np.linalg.norm(rays_world,axis=0)
        rays.append(rays_world)
    angles = np.degrees(np.arccos(np.clip(np.sum(rays[0]*rays[1],axis=0),-1,1)))
    good = np.isfinite(epipolar) & np.isfinite(repro) & np.isfinite(angles) & (epipolar < EPIPOLAR_PX) & (repro < REPROJECTION_PX) & (xyz[2] > .05) & (xyz[2] < 20) & (xyz2[2] > .05) & (xyz2[2] < 20) & (angles > MIN_ANGLE_DEG)
    return {'xy1':xy1,'xy2':xy2,'ds1':ds1,'ds2':ds2,'K1':K1,'K2':K2,'T1':T1,'T2':T2,'good':good,'angles':angles,'epipolar':epipolar,'reprojection':repro,'baseline':baseline,'candidateCount':len(candidates),'visualInlierCount':len(matches),'scaleX':sx,'scaleY':sy}


def data_pair(pair, f1, f2, roots, full_size, roi):
    height,width=full_size
    x1,x2=pair['xy1'][:,0],pair['xy2'][:,0]
    fraction = TRAIN_X_MAX if roi == 'left' else VALID_X_MIN
    region = (x1 < width*pair['scaleX']*fraction) & (x2 < width*pair['scaleX']*fraction) if roi == 'left' else (x1 > width*pair['scaleX']*fraction) & (x2 > width*pair['scaleX']*fraction)
    pair['mask'] = pair['good'] & region
    vectors=[]
    for xy,K,T,frame in ((pair['xy1'],pair['K1'],pair['T1'],f1),(pair['xy2'],pair['K2'],pair['T2'],f2)):
        filename=f"depth_{frame['videoTime']:.6f}.npy"
        candidates=[root/filename for root in roots if (root/filename).is_file()]
        if len(candidates)!=1:
            fail(f'Expected exactly one depth file named {filename} across depth directories, found {len(candidates)}')
        zmap=np.load(candidates[0],allow_pickle=False)
        if zmap.shape != full_size or not np.issubdtype(zmap.dtype,np.number):
            fail('Depth map must match raw image height and width')
        u=np.clip(np.rint(xy[:,0]/pair['scaleX']).astype(int),0,width-1)
        v=np.clip(np.rint(xy[:,1]/pair['scaleY']).astype(int),0,height-1)
        z=zmap[v,u]
        pair['mask'] &= np.isfinite(z) & (z>.05) & (z<20)
        rays=np.linalg.solve(K,np.c_[xy,np.ones(len(xy))].T)
        vectors.append((T[:3,:3] @ np.diag([1.,-1.,-1.]) @ rays * z).T)
    pair['direction_delta']=vectors[1]-vectors[0]
    pair['camera_delta']=pair['T2'][:3,3]-pair['T1'][:3,3]
    return pair


def errors(pair, scale):
    return np.linalg.norm(pair['camera_delta'] + scale*pair['direction_delta'][pair['mask']],axis=1)


def fit_scale(pair):
    if pair['mask'].sum()<MIN_MATCHES:
        fail('Too few training matches after quality and ROI filtering')
    grid=np.linspace(.1,2.,1901)
    medians=np.array([np.median(errors(pair,float(s))) for s in grid])
    index=int(np.argmin(medians))
    if index in (0,len(grid)-1):
        fail('Best scale lies on search boundary; geometry is not suitable')
    return float(grid[index])


def quantile(values):
    return [float(v) for v in np.quantile(values,[.5,.9])]


def report_pair(pair,scale,size):
    mask=pair['mask']
    if mask.sum()<MIN_MATCHES:
        fail(f'Too few matches after geometry/ROI/leakage filtering: {mask.sum()}')
    xy=np.column_stack((pair['xy1'][:,0]/size[0],pair['xy1'][:,1]/size[1]))[mask]
    return {'matches':int(mask.sum()),'visualRansacInliersBeforeRoi':pair['visualInlierCount'],
            'baselineMetersReportedByARKit':pair['baseline'],
            'triangulationAngleDegreesMedianP90':quantile(pair['angles'][mask]),
            'epipolarResidualPixelsMedianP90':quantile(pair['epipolar'][mask]),
            'triangulationReprojectionPixelsMedianP90':quantile(pair['reprojection'][mask]),
            'coordinateCoverageFractionP10P90':np.quantile(xy,[.1,.9],axis=0).tolist(),
            'correspondenceDistanceMetersOriginalMedianP90':quantile(errors(pair,1.0)),
            'correspondenceDistanceMetersCalibratedMedianP90':quantile(errors(pair,scale))}


def run(args):
    for exe in ('ffmpeg','ffprobe'):
        if not shutil.which(exe): fail(f'{exe} is required')
    metadata=json.loads((args.scan/'frame_metadata.json').read_text())
    if tuple(metadata.get(k) for k in ('schemaVersion','coordinateSystem','imageCoordinates','matrixLayout')) != (1,'arkit-world-y-up-meters','captured-image-pixels','row-major'):
        fail('Unsupported metadata format')
    frames=metadata['frames']
    if not frames: fail('No metadata frames')
    indices=nearest_frames(frames,args.train+args.validation)
    if indices[0][0]>=indices[1][0] or indices[2][0]>=indices[3][0]:
        fail('Times within each frame pair must be increasing')
    video=args.scan/'video.mp4'
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=width,height:frame=best_effort_timestamp_time','-of','json',str(video)]))
    width,height=info['streams'][0]['width'],info['streams'][0]['height']
    pts=[float(frame['best_effort_timestamp_time']) for frame in info['frames']]
    if len(pts)!=len(frames) or any(abs(pts[i]-f['videoTime']) > PTS_TOLERANCE_S or (f['imageWidth'],f['imageHeight']) != (width,height) for i,f in indices):
        fail('Video frame count, timestamps or image dimensions do not match metadata')
    new_width=min(width,1280); new_height=round(height*new_width/width)
    indices_sorted=sorted(i for i,_ in indices)
    expression='select='+'+'.join(f'eq(n\\,{i})' for i in indices_sorted)+f',scale={new_width}:{new_height},format=gray'
    raw=subprocess.check_output(['ffmpeg','-v','error','-noautorotate','-i',str(video),'-vf',expression,'-fps_mode','passthrough','-f','rawvideo','-pix_fmt','gray','-'])
    if len(raw)!=4*new_width*new_height: fail('Failed to decode four exact video frames')
    images=dict(zip(indices_sorted,np.frombuffer(raw,np.uint8).reshape(4,new_height,new_width)))
    cv2.setRNGSeed(0)
    sift=cv2.SIFT_create(nfeatures=5000)
    features={i:sift.detectAndCompute(images[i],None) for i in indices_sorted}
    train=data_pair(match_pair(features[indices[0][0]],features[indices[1][0]],indices[0][1],indices[1][1],(new_width,new_height),(height,width)),indices[0][1],indices[1][1],args.depth_dir,(height,width),'left')
    test=data_pair(match_pair(features[indices[2][0]],features[indices[3][0]],indices[2][1],indices[3][1],(new_width,new_height),(height,width)),indices[2][1],indices[3][1],args.depth_dir,(height,width),'right')
    scale=fit_scale(train)
    # Screen held-out descriptors against *all* selected train descriptors.
    # Different appearances can still correspond to the same physical surface.
    train_desc=np.concatenate([train['ds1'][train['mask']],train['ds2'][train['mask']]]).astype(np.float32)
    matcher=cv2.BFMatcher()
    nearest=[np.asarray([m.distance for m in matcher.match(ds.astype(np.float32),train_desc)]) for ds in (test['ds1'],test['ds2'])]
    screened=np.minimum(*nearest)>MIN_SIFT_CROSS_DISTANCE
    before=int(test['mask'].sum())
    test['mask'] &= screened
    result={'method':'single positive global depth scale; median training 3D correspondence distance',
      'analysisImageWidthHeight':[new_width,new_height],
      'trainingFrameSeconds':[indices[0][1]['videoTime'],indices[1][1]['videoTime']],
      'validationFrameSeconds':[indices[2][1]['videoTime'],indices[3][1]['videoTime']],
      'fixedScaleFitFromTrainingOnly':scale,
      'thresholds':{'trainRawSensorXMaximumFraction':TRAIN_X_MAX,'validationRawSensorXMinimumFraction':VALID_X_MIN,
       'siftRatio':RATIO,'siftTrainDescriptorMinimumDistance':MIN_SIFT_CROSS_DISTANCE,'ransacPixels':RANSAC_PX,
       'arkitEpipolarPixels':EPIPOLAR_PX,'triangulationReprojectionPixels':REPROJECTION_PX,
       'minimumTriangulationAngleDegrees':MIN_ANGLE_DEG,'minimumBaselineMeters':.01},
      'heldOutFeatureCandidatesBeforeDescriptorScreen':before,
      'train':report_pair(train,scale,(new_width,new_height)),
      'validation':report_pair(test,scale,(new_width,new_height)),
      'limitations':['No metric ground truth: scale, ARKit poses, and triangulation may all be wrong.',
       'Disjoint frames, image regions and SIFT screening do not guarantee disjoint 3D surfaces or tracks; manually inspect regions and test distinct scenes.',
       'Feature selection and thresholds can bias results; many nearby points on one surface are not independent observations.',
       'Matching error is not room reconstruction accuracy; no correction has been applied to input or automatically enabled.']}
    print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scan',type=Path,help='scan directory containing video.mp4 and frame_metadata.json')
    parser.add_argument('--depth-dir',type=Path,action='append',required=True,help='directory containing depth_<videoTime>.npy; may repeat')
    parser.add_argument('--train',type=float,nargs=2,required=True,metavar=('SECONDS1','SECONDS2'))
    parser.add_argument('--validation',type=float,nargs=2,required=True,metavar=('SECONDS1','SECONDS2'))
    args=parser.parse_args()
    try: run(args)
    except (ValueError,KeyError,IndexError,OSError,json.JSONDecodeError,subprocess.CalledProcessError,cv2.error,np.linalg.LinAlgError) as exc:
        print(f'error: {exc}',file=sys.stderr)
        sys.exit(1)

if __name__=='__main__': main()
