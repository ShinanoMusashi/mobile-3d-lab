import json, os, subprocess
from pathlib import Path
import cv2
import numpy as np

out=Path(os.environ['M3L_VIEWS_OUTPUT_DIR'])
out.mkdir(parents=True, exist_ok=False)
scan=Path(os.environ['M3L_SCAN_DIR'])
source=Path(os.environ['M3L_TRACK_DIR'])
frame_dir=Path(os.environ['M3L_FRAMES_DIR'])
frames=json.loads((scan/'frame_metadata.json').read_text())['frames']
for ind in (668,768):
 p=out/f'frame_{ind}.png'
 if not p.exists():
  subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-noautorotate','-i',str(scan/'video.mp4'),'-vf',f'select=eq(n\\,{ind})','-fps_mode','passthrough','-frames:v','1',str(p)],check=True)
imgs={678:cv2.imread(str(frame_dir/'frame_01.png'),cv2.IMREAD_GRAYSCALE),758:cv2.imread(str(frame_dir/'frame_09.png'),cv2.IMREAD_GRAYSCALE),668:cv2.imread(str(out/'frame_668.png'),cv2.IMREAD_GRAYSCALE),768:cv2.imread(str(out/'frame_768.png'),cv2.IMREAD_GRAYSCALE)}
if any(v is None or v.shape!=(1440,1920) for v in imgs.values()):raise RuntimeError('frame missing/wrong geometry')
Q=np.diag([1.,-1.,-1.]); summary={}
for region in ('cap','label','shoulder'):
 obj=json.loads((source/f'{region}_tracks.json').read_text()); allitems=obj['items']; candidates=allitems; results={x['trackId']:{'region':region,'trackId':x['trackId'],'frames':[]} for x in allitems}
 for source_index,target_index,key in ((678,668,'sourcePixel'),(758,768,'targetPixel')):
  src=imgs[source_index]; dst=imgs[target_index]
  ps=np.array([x[key] for x in candidates],dtype=np.float32).reshape(-1,1,2)
  forward,st,_=cv2.calcOpticalFlowPyrLK(src,dst,ps,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01))
  back,sb,_=cv2.calcOpticalFlowPyrLK(dst,src,forward,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01))
  fbp=np.linalg.norm(back.reshape(-1,2)-ps.reshape(-1,2),axis=1)
  f=frames[target_index]; k=np.array(f['intrinsics'],dtype=float); t=np.array(f['cameraToWorld'],dtype=float); assert f['trackingState']=='normal'; pos=np.array([x['worldXYZ'] for x in candidates]).T
  camera=Q@t[:3,:3].T@(pos-t[:3,3,None]); proj=k@camera
  xy=np.full_like(proj[:2],np.nan); np.divide(proj[:2],proj[2],out=xy,where=proj[2]!=0); xy=xy.T; observed=forward.reshape(-1,2); err=np.linalg.norm(xy-observed,axis=1)
  for i,x in enumerate(candidates):
   valid=bool(st[i,0] and sb[i,0] and np.isfinite(fbp[i]) and fbp[i]<.7 and np.isfinite(err[i]) and camera[2,i]>.05 and 0<=observed[i,0]<1920 and 0<=observed[i,1]<1440)
   d={'frameIndex':target_index,'observedPixel':observed[i].astype(float).tolist() if np.isfinite(observed[i]).all() else None,'reprojectionErrorPx':float(err[i]) if np.isfinite(err[i]) else None,'forwardBackwardErrorPx':float(fbp[i]) if np.isfinite(fbp[i]) else None,'valid':valid,'reason':'tracked' if valid else 'tracking_failed_or_invisible'}
   results[x['trackId']]['frames'].append(d)
 output={'region':region,'method':'endpoint bidirectional LK to frames outside 678..758 endpoint triangulation and original propagation. Valid=LK fb<0.7px and visible, not verified correspondence.','framesExcludedFromOriginalPropagation':[668,768],'items':list(results.values())}
 (out/f'{region}_views.json').write_text(json.dumps(output,indent=2)+'\n')
 summary[region]={}
 for n in (668,768):
  records=[y for x in results.values() for y in x['frames'] if y['frameIndex']==n and y['valid']]
  errors=[x['reprojectionErrorPx'] for x in records];summary[region][n]={'valid':len(records),'candidate':len(candidates),'median_px':round(float(np.median(errors)),3) if errors else None,'p90_px':round(float(np.quantile(errors,.9)),3) if errors else None,'under2px':sum(x<2 for x in errors)}
print(json.dumps(summary,indent=2))
(out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
