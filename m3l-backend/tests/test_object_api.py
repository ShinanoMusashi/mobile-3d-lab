"""The object pipeline reuses exactly the masks reviewed by the user."""
import json
import numpy as np
import cv2
from fastapi.testclient import TestClient
from m3l_backend.main import create_app
from test_da3_api import make_scan, fake_result, wait_for


def test_object_preview_and_generation_keep_original_and_bound_ids(tmp_path, monkeypatch):
    def runner(scan, out, ids):
        fake_result(out, ids)
        manifest = json.loads((out/'manifest.json').read_text())
        for i, frame in enumerate(manifest['frameResults']):
            frame['intrinsicsProcessed'] = [[100,0,80],[0,100,60],[0,0,1]]
            np.save(out/f'depth_{i:03}.npy', np.ones((120,160), np.float32))
        (out/'manifest.json').write_text(json.dumps(manifest))
    image = np.full((120,160,3), 220, np.uint8)
    cv2.rectangle(image,(60,35),(95,90),(10,30,80),-1)
    monkeypatch.setattr('m3l_backend.object_reconstruction.load_images', lambda store, scan, indices: [image.copy() for _ in indices])
    app = create_app(tmp_path, da3_runner=runner)
    scan = make_scan(app)
    with TestClient(app) as client:
        url = f'/api/scans/{scan}/da3-reconstruction'
        assert client.post(url,json={'frameIndices':[1,3,6]}).status_code == 202
        state = wait_for(client,url); assert state['status'] == 'completed'
        base = url + '/' + state['jobId']
        assert client.post(base+'/object-preview',json={'regions':[]}).status_code == 422
        regions = [{'frameIndex':i,'rect':[.3,.2,.4,.65]} for i in [1,3,6]]
        wrong = [{'frameIndex':i,'rect':[.3,.2,.4,.65]} for i in [1,3,7]]
        assert client.post(base+'/object-preview',json={'regions':wrong}).status_code == 422
        response = client.post(base+'/object-preview',json={'regions':regions})
        assert response.status_code == 200, response.text
        preview = response.json()
        assert len(preview['frames']) == 3 and all(f['overlayDataUrl'].startswith('data:image/png;base64,') for f in preview['frames'])
        assert client.post(base+'/object-reconstruction',json={'previewId':'../../fake'}).status_code == 422
        generated = client.post(base+'/object-reconstruction',json={'previewId':preview['previewId']})
        assert generated.status_code == 200, generated.text
        body = generated.json(); report = body['report']
        assert report['totalPoints'] > 0 and sum(report['categories'].values()) == report['totalPoints']
        assert client.get(body['pointCloudUrl']).content.startswith(b'ply\n')
        if body['supportedPointCloudUrl']:
            assert client.get(body['supportedPointCloudUrl']).content.startswith(b'ply\n')
        assert client.post(base+'/object-reconstruction',json={'previewId':preview['previewId']}).status_code == 422
        history = client.get(base+'/object-reconstruction/history').json()['objects']
        assert len(history) == 1 and history[0]['pointCloudUrl'] == body['pointCloudUrl']
        assert client.delete(base+'/object-preview/'+preview['previewId']).status_code == 409
        second = client.post(base+'/object-preview',json={'regions':regions}).json()
        assert client.delete(base+'/object-preview/'+second['previewId']).status_code == 200
        assert client.get(state['pointCloudUrl']).status_code == 200
        assert client.get(body['pointCloudUrl'].replace(scan, 'invalid')).status_code == 404
