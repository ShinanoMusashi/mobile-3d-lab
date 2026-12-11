#!/usr/bin/env python3
"""Experimental trajectory evidence, not ground truth and no auto-removal."""
import argparse,json,os
from pathlib import Path
import cv2,numpy as np
SOURCE=Path(os.environ.get('M3L_TRACK_DIR', '.'))
VIEWS=Path(os.environ.get('M3L_VIEWS_DIR', '.'))
FRAME_DIR=Path(os.environ.get('M3L_FRAMES_DIR', '.'))
FRAME_IDS=list(range(678,759,10))

def part_contains_patch(mask, xy, r=10):
 x,y=np.rint(xy).astype(int); h,w=mask.shape
 return bool(x-r>=0 and y-r>=0 and x+r<w and y+r<h and np.all(mask[y-r:y+r+1,x-r:x+r+1]))

def patch(img,xy,r=10):
 x,y=np.rint(xy).astype(int);h,w=img.shape
 if x-r<0 or y-r<0 or x+r>=w or y+r>=h:return None
 return img[y-r:y+r+1,x-r:x+r+1].astype(np.float32)

def photo(a,b):
 if a is None or b is None:return None
 a=a.ravel();b=b.ravel();aa=a-a.mean();bb=b-b.mean();denom=float(np.linalg.norm(aa)*np.linalg.norm(bb))
 return {'medianIntensityDifference':float(np.median(b)-np.median(a)),'ncc':float(np.dot(aa,bb)/denom) if denom>1e-5 else None}

def classify(geom,reproduces,failed,views,verified=False):
 valid=[v for v in views if v.get('valid') and v.get('reprojectionErrorPx') is not None]
 bad=[v for v in valid if v['reprojectionErrorPx']>3.0]
 if not geom:return 'suspect',['原端点几何筛选未通过']
 if not reproduces:return 'unknown',['重新追踪的终点与保存的终点不一致']
 if failed:return 'unknown',['中间帧追踪失败或前后向误差过大']
 if len(bad)>=2:return 'suspect',['两个额外视角重投影误差均超过3像素']
 reasons=[]
 if not verified:reasons.append('缺逐帧完整物体掩码，LK金字塔实际支持范围也不能确认')
 if len(valid)<2:reasons.append('不足两个可用的额外视角观测')
 if reasons:return 'unknown',reasons
 return 'supported',['仅通过预设检查，不代表真实对应']

def test():
 mask=np.ones((25,25),np.uint8);assert part_contains_patch(mask,[12,12]);assert not part_contains_patch(mask,[2,2]);mask[12,12]=0;assert not part_contains_patch(mask,[12,12])
 assert classify(True,True,False,[])[0]=='unknown'
 assert classify(False,True,False,[])[0]=='suspect'
 assert classify(True,True,False,[{'valid':True,'reprojectionErrorPx':5},{'valid':True,'reprojectionErrorPx':4}])[0]=='suspect'
 assert classify(True,True,False,[{'valid':True,'reprojectionErrorPx':1},{'valid':True,'reprojectionErrorPx':2}],True)[0]=='supported'
 assert photo(None,None) is None
 print('trajectory-quality synthetic tests passed')

def main(root,out,views):
 rgb=[cv2.imread(str(FRAME_DIR/f'frame_{i+1:02}.png')) for i in range(9)]
 if any(x is None for x in rgb):raise ValueError('missing input frame')
 gray=[cv2.cvtColor(x,cv2.COLOR_BGR2GRAY) for x in rgb]
 if gray[0].shape!=(1440,1920):raise ValueError('unexpected frame shape')
 out.mkdir(parents=True,exist_ok=False)
 report={'algorithm':'exploratory trajectory evidence; no automatic removal or depth correction','thresholds':{'stepForwardBackwardPx':0.7,'endpointAgreementPx':0.5,'extraViewErrorPx':3,'extraBadViewsForSuspect':2,'sourcePartPatchRadiusPx':10},'limitations':['No reviewed per-frame object masks; source ROI is only an object part.','LK maxLevel=3: pyramid support exceeds a 21x21 window at original resolution.','Photometric change is a risk clue, not a reflection detector: lighting, exposure and perspective also change it.','Extra views share video, poses and textures, so are not ground truth.','Cap symmetry and repeated text may yield consistently wrong matches.','Includes only originally surviving tracks.'],'regions':{}}
 for name in ('cap','label','shoulder'):
  data=json.loads((root/f'{name}_tracks.json').read_text());items=data['items']; mask=np.zeros(gray[0].shape,np.uint8);cv2.fillPoly(mask,[np.asarray(data['roi_polygon_pixels'],np.int32)],255)
  original=np.array([i['sourcePixel'] for i in items],np.float32).reshape(-1,1,2);cur=original.copy();hist=[[p[0].tolist()] for p in original];alive=np.ones(len(items),bool);fbmax=np.zeros(len(items),float)
  for j in range(1,len(gray)):
   nxt,st,_=cv2.calcOpticalFlowPyrLK(gray[j-1],gray[j],cur,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01));back,sb,_=cv2.calcOpticalFlowPyrLK(gray[j],gray[j-1],nxt,None,winSize=(21,21),maxLevel=3,criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,30,.01))
   fb=np.linalg.norm(back.reshape(-1,2)-cur.reshape(-1,2),axis=1);alive &= (st.ravel()==1)&(sb.ravel()==1)&np.isfinite(fb)&(fb<.7);fbmax=np.maximum(fbmax,np.nan_to_num(fb,nan=1e9));cur=nxt
   for k,p in enumerate(cur.reshape(-1,2)):hist[k].append(p.tolist())
  path=views/f'{name}_views.json'; raw=json.loads(path.read_text()); view_map={int(v['trackId']):v.get('frames',[]) for v in raw['items']}
  canvas=np.hstack([cv2.resize(rgb[0],(960,720)),cv2.resize(rgb[-1],(960,720))]);result=[]
  for i,item in enumerate(items):
   end_delta=float(np.linalg.norm(cur[i,0]-np.asarray(item['targetPixel']))); vv=view_map.get(int(item['trackId']),[])
   state,reasons=classify(bool(item['geometryCandidate']),end_delta<.5,not bool(alive[i]),vv,False)
   ps=part_contains_patch(mask,item['sourcePixel']); pp=photo(patch(gray[0],item['sourcePixel']),patch(gray[-1],item['targetPixel'])); series=[{'frameIndex':f,'change':photo(patch(gray[0],item['sourcePixel']),patch(g,pos))} for f,g,pos in zip(FRAME_IDS,gray,hist[i])]
   risks=[]
   if any(q['change'] and (abs(q['change']['medianIntensityDifference'])>40 or q['change']['ncc'] is not None and q['change']['ncc']<.55) for q in series):risks.append('photometric change: unknown cause, not proof of reflection')
   if not ps:risks.append('source 21x21 crosses part ROI; not proof of crossing object')
   result.append({'trackId':item['trackId'],'status':state,'reasons':reasons,'riskFlags':risks,'sourcePixel':item['sourcePixel'],'targetPixel':item['targetPixel'],'sourcePartRoiContains21x21':ps,'fullSequenceObjectMaskCoverage':'unknown','retracedMaxForwardBackwardErrorPx':float(fbmax[i]),'retracedEndpointDifferencePx':end_delta,'additionalViews':vv,'photometricChange':pp,'photometricSeries':series,'trajectory':[{'frameIndex':f,'pixel':p} for f,p in zip(FRAME_IDS,hist[i])]})
   c={'unknown':(0,200,240),'suspect':(30,50,230),'supported':(40,210,50)}[state];p1=tuple(np.rint(np.array(item['sourcePixel'])/2).astype(int));p2=tuple(np.rint(np.array(item['targetPixel'])/2+[960,0]).astype(int));cv2.circle(canvas,p1,3,c,-1);cv2.circle(canvas,p2,3,c,-1)
  counts={s:sum(v['status']==s for v in result) for s in ('supported','suspect','unknown')};geom_total=sum(bool(x['geometryCandidate']) for x in items);contained=sum(bool(x['geometryCandidate']) and part_contains_patch(mask,x['sourcePixel']) for x in items)
  report['regions'][name]={'totalSurvivors':len(items),'originalGeometryCandidates':geom_total,'sourcePartRoiContains21x21ForGeometryCandidates':contained,'states':counts,'tracks':result}
  cv2.rectangle(canvas,(0,0),(1919,38),(0,0,0),-1);cv2.putText(canvas,f'{name}: amber unknown, red suspect, green conditional; not truth',(10,25),cv2.FONT_HERSHEY_SIMPLEX,.52,(255,255,255),1,cv2.LINE_AA);cv2.imwrite(str(out/f'{name}_quality.jpg'),canvas,[cv2.IMWRITE_JPEG_QUALITY,85])
 (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n');print(json.dumps({k:{x:v[x] for x in ('totalSurvivors','originalGeometryCandidates','sourcePartRoiContains21x21ForGeometryCandidates','states')} for k,v in report['regions'].items()},ensure_ascii=False))

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--test',action='store_true');p.add_argument('--source',type=Path,default=SOURCE);p.add_argument('--out',type=Path);p.add_argument('--views',type=Path,default=VIEWS);a=p.parse_args()
 if a.test:test()
 elif not a.out:p.error('--out required')
 else:main(a.source,a.out,a.views)
