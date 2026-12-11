#!/usr/bin/env python3
"""Offline continuous evidence. No validity labels, no filtering, no estimates."""
import argparse, json, csv, os
from pathlib import Path
import cv2
import numpy as np
SRC=Path(os.environ.get('M3L_TRACK_DIR', '.'))
VIEW=Path(os.environ.get('M3L_VIEWS_DIR', '.'))
PRIOR=Path(os.environ.get('M3L_ASSESS_REPORT', 'report.json'))
FRAME_DIR=Path(os.environ.get('M3L_FRAMES_DIR', '.'))

def colour(x):
    # BGR: blue = lower residual, yellow = higher; thresholds are not ground truth.
    t=np.clip(x/4,0,1); return (int(220*(1-t)),int(100+130*t),int(20+210*t))

def compute(area):
    base=json.loads((SRC/f'{area}_tracks.json').read_text())
    views=json.loads((VIEW/f'{area}_views.json').read_text())
    prior=json.loads(PRIOR.read_text())['regions'][area]['tracks']
    vm={int(i['trackId']): i['frames'] for i in views['items']};pm={int(i['trackId']):i for i in prior}
    rows=[]
    for t in base['items']:
        tid=int(t['trackId']); v=vm[tid]; p=pm[tid]
        d={'id':tid,'sourcePixel':t['sourcePixel'],'targetPixel':t['targetPixel'],'epipolarSampsonPx':t['epipolarPx'],'endpointReprojectionPx':t['reprojectionPx'],'parallaxDegrees':t['parallaxDegrees'],'oldGeometryGate':t['geometryCandidate'],'extraViews':v,'source21x21InsidePartROI':p['sourcePartRoiContains21x21'],'trackingWindowFullSequence':'unknown: no reviewed object masks or pyramid-support test','reflection':'unknown: photometric signals are not ground truth'}
        rows.append(d)
    return rows

def render(area,rows,out):
    image=cv2.imread(str(FRAME_DIR/'frame_01.png'))
    if image is None: raise ValueError('frame missing')
    # Contiguous bottle crop with generous margins in 1920x1440 raw-pixel coordinates.
    crop=image[520:800,580:1040].copy(); crop=cv2.resize(crop,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC)
    canvas=np.full((690,980,3),22,np.uint8);canvas[70:630,30:950]=crop
    for row in rows:
        x,y=row['sourcePixel']; p=(int(round((x-580)*2+30)),int(round((y-520)*2+70)))
        if 30<=p[0]<950 and 70<=p[1]<630:cv2.circle(canvas,p,4,colour(row['epipolarSampsonPx']),-1,cv2.LINE_AA)
    cv2.putText(canvas,f'{area} | epipolar residual (px), blue low -> yellow high',(25,22),cv2.FONT_HERSHEY_SIMPLEX,.58,(240,240,240),1,cv2.LINE_AA)
    cv2.putText(canvas,'Not correct / incorrect labels; old gate 2px; source 678',(25,48),cv2.FONT_HERSHEY_SIMPLEX,.53,(225,225,225),1,cv2.LINE_AA)
    for x in range(240):
        cv2.line(canvas,(35+x,645),(35+x,657),colour(x*4/239),1)
    cv2.putText(canvas,'0',(35,678),cv2.FONT_HERSHEY_SIMPLEX,.44,(230,230,230),1,cv2.LINE_AA)
    cv2.putText(canvas,'2 px',(147,678),cv2.FONT_HERSHEY_SIMPLEX,.44,(230,230,230),1,cv2.LINE_AA)
    cv2.putText(canvas,'4+ px',(245,678),cv2.FONT_HERSHEY_SIMPLEX,.44,(230,230,230),1,cv2.LINE_AA)
    cv2.imwrite(str(out/f'{area}_continuous.png'),canvas)

def run(out):
    out.mkdir(parents=True,exist_ok=False)
    report={'description':'Continuous evidence for every surviving track including tracks previously marked red; lower residual is not proof of physical correspondence','limits':['Automatic exposure, reflection, symmetry and repeated texture can mislead optical flow.','Extra 668/768 views share video, poses and texture; not independent truth.','No reviewed per-frame full-object masks: patch/pyramid support in object unknown.','Epipolar threshold counts only that condition, not all old gate conditions.','Original LK discarded points are not in this report.'],'oldThresholds':{'sampsonPx':2,'endpointReprojectionPx':2,'minParallaxDeg':1},'regions':{}}
    with (out/'tracks.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['part','track_id','source_x','source_y','sampson_px','endpoint_reproj_px','old_gate','view668_px','view768_px','window_coverage'])
        for area in ['cap','label','shoulder']:
            rows=compute(area);render(area,rows,out)
            for r in rows:
                by={x['frameIndex']:x for x in r['extraViews']}
                w.writerow([area,r['id'],*r['sourcePixel'],r['epipolarSampsonPx'],r['endpointReprojectionPx'],r['oldGeometryGate'],by.get(668,{}).get('reprojectionErrorPx'),by.get(768,{}).get('reprojectionErrorPx'),'unknown'])
            old=[x for x in rows if not x['oldGeometryGate']]
            report['regions'][area]={'count':len(rows),'oldGateNotPassed':len(old),'sampsonOnlyBelow2':sum(r['epipolarSampsonPx']<2 for r in rows),'sampsonOnlyBelow3':sum(r['epipolarSampsonPx']<3 for r in rows),'tracks':rows}
    (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    print({k:{j:v[j] for j in ('count','oldGateNotPassed','sampsonOnlyBelow2','sampsonOnlyBelow3')} for k,v in report['regions'].items()})

def test():
    assert colour(0) != colour(4)
    assert colour(4) == colour(40)
    print('evidence colour scale synthetic tests passed')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--test',action='store_true');p.add_argument('--out',type=Path);a=p.parse_args()
    if a.test:test()
    elif a.out:run(a.out)
    else:p.error('--out required')
