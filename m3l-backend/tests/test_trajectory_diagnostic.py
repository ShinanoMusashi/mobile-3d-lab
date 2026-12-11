import json
from pathlib import Path
import numpy as np
import pytest
from m3l_backend.trajectory_diagnostic import _geometry, _validate_polygon, run_diagnostic


def test_geometry_known_motion_and_zero_baseline():
    k=np.array([[100.,0,50],[0,100.,50],[0,0,1]])
    p1=np.eye(4); p2=np.eye(4); p2[0,3]=0.1
    a=np.array([[50.,50.]]); b=np.array([[45.,50.]])
    g=_geometry(a,b,k,p1,k,p2)[0]
    assert g['positiveDepth'] and abs(g['sourceAxialDepthMeters']-2)<1e-6
    assert g['epipolarPx']<1e-8 and g['endpointReprojectionPx']<1e-8
    assert _geometry(a,b,k,p1,k,p1)==[None]


@pytest.mark.parametrize('polygon', [[], [[0,0],[0,0],[0,0]], [[0,0],[1,0],[float('nan'),1]], [[0,0],[1,0],[101,1]], [[False,0],[1,0],[0,1]]])
def test_polygon_rejects_invalid(polygon):
    with pytest.raises(ValueError): _validate_polygon(polygon,100,100)


def test_run_validates_before_touching_inputs(tmp_path):
    scan=tmp_path/'scan'; scan.mkdir()
    out=tmp_path/'out'; out.mkdir()
    with pytest.raises(ValueError):
        run_diagnostic(scan,out,start_index=0,end_index=121,polygon=[[0,0],[1,0],[0,1]])
    assert list(out.iterdir())==[]
    with pytest.raises(ValueError):
        run_diagnostic(scan,out,start_index=0,end_index=3,polygon=[[0,0],[1,0],[0,1]])
    assert list(out.iterdir())==[]


def test_synthetic_run_handles_missing_extra_views_and_preserves_unknown(tmp_path, monkeypatch):
    import cv2
    import m3l_backend.trajectory_diagnostic as d
    scan=tmp_path/'scan';scan.mkdir();out=tmp_path/'out';out.mkdir()
    pose=np.eye(4);pose2=np.eye(4);pose2[0,3]=0.1
    k=[[100.,0,60.],[0,100.,60.],[0,0,1.]]
    def frame(t,p): return {'videoTime':t,'trackingState':'normal','imageWidth':120,'imageHeight':120,'intrinsics':k,'cameraToWorld':p.tolist()}
    metadata={'schemaVersion':1,'imageCoordinates':'captured-image-pixels','matrixLayout':'row-major','coordinateSystem':'arkit-world-y-up-meters','frames':[frame(0.,pose),frame(.1,pose),frame(.2,pose2)]}
    (scan/'frame_metadata.json').write_text(json.dumps(metadata))
    a=np.random.default_rng(4).integers(0,256,(120,120,3),dtype=np.uint8)
    a=cv2.GaussianBlur(a,(3,3),0);b=np.roll(a,-5,axis=1)
    monkeypatch.setattr(d,'_probe',lambda _: (120,120,[0.,.1,.2]))
    monkeypatch.setattr(d,'_decode',lambda video,indices,w,h: np.stack([a if i==0 else b for i in indices]))
    result=d.run_diagnostic(scan,out,start_index=0,end_index=2,polygon=[[10,10],[110,10],[110,110],[10,110]])
    assert result['seedCount']>0 and result['survivedCount']>0
    assert result['extraFrameIndices']==[]
    assert all(t['status']=='unknown' and t['additionalViews']==[] for t in result['tracks'])
    assert (out/'summary.json').is_file() and (out/'tracks.png').is_file()
    assert json.loads((out/'summary.json').read_text())['polygonPixels']==[[10.,10.],[110.,10.],[110.,110.],[10.,110.]]


def test_flow_discards_points_outside_each_frame():
    from m3l_backend.trajectory_diagnostic import _valid_flow
    # Includes all four edges, NaN, an excessive backward discrepancy, and failed status.
    points=np.array([[[0,0]],[[99.9,49.9]],[[-0.1,10]],[[100,10]],[[10,-0.1]],[[10,50]],[[np.nan,10]],[[20,20]],[[30,30]]],np.float32)
    status=np.ones((len(points),1),np.uint8);status[-1]=0
    reverse=np.ones_like(status);fb=np.zeros(len(points));fb[-2]=0.7
    assert _valid_flow(points,status,reverse,fb,100,50).tolist()==[True,True,False,False,False,False,False,False,False]
