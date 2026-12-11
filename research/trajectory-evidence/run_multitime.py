import json, os
from pathlib import Path
import cv2,numpy as np
root=Path(os.environ['M3L_FRAMES_DIR'])
scan=Path(os.environ['M3L_SCAN_DIR'])
out=Path(os.environ['M3L_TRACK_OUTPUT_DIR'])
out.mkdir(parents=True, exist_ok=False)
frames=json.loads((scan/'frame_metadata.json').read_text())['frames']; idx=list(range(678,759,10)); rgb=[cv2.imread(str(root/f'frame_{i+1:02}.png')) for i in range(len(idx))]; assert all(x is not None for x in rgb)
gray=[cv2.cvtColor(x,cv2.COLOR_BGR2GRAY) for x in rgb]; assert gray[0].shape==(1440,1920)
# Human-defined masks: strictly inside visible object on frame 678; not automatic segmentation.
polys={'label':[[642,625],[727,625],[731,691],[713,708],[655,695]], 'shoulder':[[779,583],[815,562],[850,569],[864,593],[857,699],[837,728],[785,706]], 'cap':[[896,611],[920,596],[958,600],[981,619],[985,675],[962,700],[927,704],[900,686]]}
Q=np.diag([1.,-1.,-1.]);f1,f2=[frames[i] for i in (idx[0],idx[-1])];K1,K2=[np.asarray(f['intrinsics'],float) for f in (f1,f2)];T1,T2=[np.asarray(f['cameraToWorld'],float) for f in (f1,f2)];R=Q@T2[:3,:3].T@T1[:3,:3]@Q;t=Q@T2[:3,:3].T@(T1[:3,3]-T2[:3,3]);sk=np.array([[0,-t[2],t[1]],[t[2],0,-t[0]],[-t[1],t[0],0]]); F=np.linalg.inv(K2).T@sk@R@np.linalg.inv(K1);P1=K1@np.c_[np.eye(3),np.zeros(3)];P2=K2@np.c_[R,t]

def project(K,x):
 uv=K@x
 with np.errstate(divide='ignore',invalid='ignore'):return (uv[:2]/uv[2]).T
summary={}
for name,poly in polys.items():
 mask=np.zeros(gray[0].shape,np.uint8);cv2.fillPoly(mask,[np.array(poly,np.int32)],255);cv2.setRNGSeed(1)
 pts=cv2.goodFeaturesToTrack(gray[0],maxCorners=200,qualityLevel=.006,minDistance=5,mask=mask,blockSize=5)
 if pts is None:summary[name]={'seed':0};continue
 orig=pts.reshape(-1,2).copy();current=pts.copy();ids=np.arange(len(orig));hist={int(i):[orig[i].tolist()] for i in ids};steps=[]
 for j in range(1,len(idx)):
  fwd,st,_=cv2.calcOpticalFlowPyrLK(gray[j-1],gray[j],current,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01)); back,sb,_=cv2.calcOpticalFlowPyrLK(gray[j],gray[j-1],fwd,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01));fb=np.linalg.norm(back.reshape(-1,2)-current.reshape(-1,2),axis=1);good=(st.ravel()==1)&(sb.ravel()==1)&(fb<.7)&np.isfinite(fb);ids=ids[good];current=fwd[good].reshape(-1,1,2)
  for k,v in zip(ids,current.reshape(-1,2)):hist[int(k)].append(v.tolist())
  steps.append(len(ids))
  if not len(ids):break
 if len(steps)!=len(idx)-1 or not len(ids):summary[name]={'seed':len(orig),'surviving':0};continue
 a=orig[ids].astype(float);b=current.reshape(-1,2).astype(float); ah=np.c_[a,np.ones(len(a))]; bh=np.c_[b,np.ones(len(b))];l2=(F@ah.T).T;l1=(F.T@bh.T).T;den=np.sqrt(l1[:,0]**2+l1[:,1]**2+l2[:,0]**2+l2[:,1]**2);epi=np.abs(np.sum(bh*l2,axis=1))/den
 Xh=cv2.triangulatePoints(P1,P2,a.T,b.T);X=Xh[:3]/Xh[3];X2=R@X+t[:,None]; repro=np.maximum(np.linalg.norm(project(K1,X)-a,axis=1),np.linalg.norm(project(K2,X2)-b,axis=1));r1=T1[:3,:3]@Q@np.linalg.solve(K1,ah.T);r2=T2[:3,:3]@Q@np.linalg.solve(K2,bh.T);r1/=np.linalg.norm(r1,axis=0);r2/=np.linalg.norm(r2,axis=0);angle=np.degrees(np.arccos(np.clip(np.sum(r1*r2,axis=0),-1,1)))
 # endpoint must lie in broad manually inspected bottle boundary, not a proof of same physical surface
 endmask=(b[:,0]>=675)&(b[:,0]<=1150)&(b[:,1]>=550)&(b[:,1]<=850)
 ok=np.isfinite(epi)&np.isfinite(repro)&(epi<2)&(repro<2)&(X[2]>.05)&(X2[2]>.05)&(angle>1)&endmask
 world=(T1[:3,:3]@Q@X+T1[:3,3,None]).T
 items=[{'trackId':int(ids[i]),'sourceFrame':idx[0],'targetFrame':idx[-1],'sourcePixel':a[i].tolist(),'targetPixel':b[i].tolist(),'worldXYZ':world[i].tolist(),'sourceCameraAxialDepthM':float(X[2,i]),'epipolarPx':float(epi[i]),'reprojectionPx':float(repro[i]),'parallaxDegrees':float(angle[i]),'geometryCandidate':bool(ok[i])} for i in range(len(ids))]
 result={'region':name,'roi_polygon_pixels':poly,'frames':idx,'items':items,'limitation':'Manual conservative start polygon and broad target bottle box; LK patches can leak across object edges; geometric candidates are not verified matches; same poses used for filtering and triangulation; no paper or model depth used in estimation.'};(out/f'{name}_tracks.json').write_text(json.dumps(result,indent=2));
 canvas=np.hstack([cv2.resize(rgb[0],(960,720)),cv2.resize(rgb[-1],(960,720))]);cv2.polylines(canvas,[np.array(poly,np.int32)//2],True,(0,255,255),2)
 for i in range(len(a)):
  c=(30,210,30) if ok[i] else (50,50,220);aa=tuple(np.rint(a[i]/2).astype(int));bb=tuple(np.rint(b[i]/2+[960,0]).astype(int));cv2.line(canvas,aa,bb,c,1);cv2.circle(canvas,aa,3,c,-1);cv2.circle(canvas,bb,3,c,-1)
 cv2.rectangle(canvas,(0,0),(1919,35),(0,0,0),-1);cv2.putText(canvas,f'{name} 678-758: green geometric candidate, red rejected, human ROI',(10,24),cv2.FONT_HERSHEY_SIMPLEX,.55,(255,255,255),1,cv2.LINE_AA);cv2.imwrite(str(out/f'{name}_tracks.jpg'),canvas)
 summary[name]={'seed':len(orig),'surviving':len(ids),'candidate':int(ok.sum()),'baseline_m':float(np.linalg.norm(t)),'median_parallax_deg':float(np.median(angle[ok])) if ok.any() else None,'median_epi_px':float(np.median(epi[ok])) if ok.any() else None,'median_reprojection_px':float(np.median(repro[ok])) if ok.any() else None,'steps':steps};print(name,summary[name],flush=True)
(out/'summary.json').write_text(json.dumps(summary,indent=2))
