"""Height comparison does not feed the known value into geometry."""
import json
import cv2
import numpy as np
from fastapi.testclient import TestClient
from m3l_backend.main import create_app
from test_da3_api import fake_result, make_scan, wait_for


def test_height_uses_chosen_frames_and_reference_only_for_comparison(tmp_path, monkeypatch):
    def runner(scan,out,ids):
        fake_result(out,ids)
        m=json.loads((out/'manifest.json').read_text())
        for i,row in enumerate(m['frameResults']):
            row['intrinsicsProcessed']=[[100,0,80],[0,100,60],[0,0,1]]
            np.save(out/f'depth_{i:03}.npy',np.ones((120,160),np.float32))
        (out/'manifest.json').write_text(json.dumps(m))
    monkeypatch.setattr('m3l_backend.height_diagnostic.load_images',lambda store,scan,ids:[np.zeros((120,160,3),np.uint8) for _ in ids])
    app=create_app(tmp_path,da3_runner=runner); scan=make_scan(app)
    with TestClient(app) as client:
        url=f'/api/scans/{scan}/da3-reconstruction'
        assert client.post(url,json={'frameIndices':[1,3,6]}).status_code==202
        state=wait_for(client,url); assert state['status']=='completed'
        path=url+'/'+state['jobId']+'/height-diagnostic'
        regions=[{'frameIndex':i,'topRect':[.4,.15,.1,.1], 'supportRect':[.4,.65,.1,.1]} for i in [1,3]]
        first=client.post(path,json={'regions':regions}); assert first.status_code==200, first.text
        a=first.json(); assert a['report']['referenceComparison'] is None
        assert len(a['frames'])==2 and a['frames'][0]['overlayDataUrl'].startswith('data:image/png;base64,')
        second=client.post(path,json={'regions':regions,'referenceHeightCm':21}); assert second.status_code==200, second.text
        b=second.json(); assert a['report']['frameMedianMeters']==b['report']['frameMedianMeters']
        assert b['report']['referenceComparison']['referenceHeightCm']==21
        assert b['report']['provenance']['regions']==regions
        assert client.post(path,json={'regions':regions,'referenceHeightCm':0}).status_code==422
        assert client.post(path,json={'regions':regions,'referenceHeightCm':True}).status_code==422
        assert client.post(path,json={'regions':[regions[1],regions[0]]}).status_code==422
        assert client.post(path,json={'regions':[dict(regions[0],frameIndex=7)]}).status_code==422
        assert client.post(path,json={'regions':[dict(regions[0],supportRect=regions[0]['topRect'])]}).status_code==422
        assert client.get(state['pointCloudUrl']).status_code==200
