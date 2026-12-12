"""DA3 jobs remain isolated from DA2 and share the single worker."""
import json
import threading
import time

from fastapi.testclient import TestClient
from m3l_backend.main import create_app
from m3l_backend.schemas import MotionClip


def make_scan(app, with_metadata=True):
    clip = MotionClip.model_validate({'startedAt':'2026-01-01T00:00:00Z','endedAt':'2026-01-01T00:00:02Z','samples':[{'t':0.}]})
    frames = [{'timestamp':float(i), 'videoTime':float(i), 'imageWidth':160, 'imageHeight':120,
               'intrinsics':[[100,0,80],[0,100,60],[0,0,1]], 'cameraToWorld':[[1,0,0,i/100],[0,1,0,0],[0,0,1,0],[0,0,0,1]],
               'trackingState':'normal'} for i in range(8)]
    metadata = {'schemaVersion':1,'coordinateSystem':'arkit-world-y-up-meters','imageCoordinates':'captured-image-pixels',
                'matrixLayout':'row-major','videoTrackTransform':[1,0,0,1,0,0],'frames':frames}
    return app.state.store.create(b'video',clip,json.dumps(metadata).encode() if with_metadata else None).id


def fake_ply(count):
    return (f'ply\nformat binary_little_endian 1.0\nelement vertex {count}\n'
            'property float x\nproperty float y\nproperty float z\n'
            'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n').encode() + bytes(15*count)


def fake_result(out, ids):
    out.mkdir()
    frame_rows = []
    for i, frame in enumerate(ids):
        name=f'frame_{i:03d}.ply'; (out/name).write_bytes(fake_ply(1))
        frame_rows.append({'frameIndex':frame,'ply':name,'pointCount':1})
    (out/'combined.ply').write_bytes(fake_ply(len(ids)))
    (out/'manifest.json').write_text(json.dumps({'frameResults':frame_rows,'automaticSelection':{'selectedFrameCount':len(ids)}}))


def wait_for(client,url):
    for _ in range(150):
        state=client.get(url).json()
        if state['status'] in ('completed','failed'): return state
        time.sleep(.02)
    raise AssertionError('DA3 job did not finish')


def test_da3_versions_preserve_da2_and_older_downloads(tmp_path):
    calls=[]
    def runner(scan,out,ids):
        calls.append(ids); fake_result(out,ids or [1,3,6])
    app=create_app(tmp_path,da3_runner=runner); scan=make_scan(app)
    da2=tmp_path/scan/'reconstruction-result'; da2.mkdir(); (da2/'keep').write_text('original')
    with TestClient(app) as client:
        url=f'/api/scans/{scan}/da3-reconstruction'
        assert client.get(url).json()['status']=='unavailable'
        a=client.post(url,json={}); assert a.status_code==202
        first=wait_for(client,url); assert first['status']=='completed' and first['frameIndices']==[1,3,6]
        first_url=first['pointCloudUrl']; assert client.get(first_url).content==fake_ply(3)
        b=client.post(url,json={'frameIndices':[2,4,7]}); assert b.status_code==202
        second=wait_for(client,url); assert second['status']=='completed' and second['frameIndices']==[2,4,7]
        assert first['jobId']!=second['jobId'] and client.get(first_url).content==fake_ply(3)
        assert client.get(second['pointCloudUrl']).status_code==200
        assert client.get(f'/api/scans/{scan}/da3-reconstruction/not-a-uuid/point-cloud').status_code==404
    assert calls==[None,[2,4,7]] and (da2/'keep').read_text()=='original'


def test_validation_and_job_isolation(tmp_path):
    app=create_app(tmp_path,da3_runner=lambda *args:None); scan=make_scan(app); no_meta=make_scan(app,False)
    with TestClient(app) as client:
        url=f'/api/scans/{scan}/da3-reconstruction'
        for body in [{'frameIndices':[1,2]}, {'frameIndices':[3,2,4]}, {'frameIndices':[1,1,2]},
                     {'frameIndices':[True,2,4]}, {'frameIndices':[-1,2,4]}, {'frameIndices':[1,2,3,4,5,6]}, {'other':1}]:
            assert client.post(url,json=body).status_code==422
        assert client.post(url,json={'frameIndices':[1,3,9]}).status_code==409
        assert client.post(f'/api/scans/{no_meta}/da3-reconstruction',json={}).status_code==409
        assert client.post('/api/scans/not-a-uuid/da3-reconstruction',json={}).status_code==404


def test_rejects_unsupported_coordinate_system_before_queue(tmp_path):
    calls=[]
    app=create_app(tmp_path,da3_runner=lambda *args:calls.append(args)); scan=make_scan(app)
    path=tmp_path/scan/'frame_metadata.json'; data=json.loads(path.read_text()); data['coordinateSystem']='arcore-world-y-up-meters'; path.write_text(json.dumps(data))
    with TestClient(app) as client:
        response=client.post(f'/api/scans/{scan}/da3-reconstruction',json={})
        assert response.status_code==409 and 'ARKit' in response.json()['detail']
    assert not calls and not (tmp_path/scan/'da3-reconstruction-runs').exists()


def test_single_da3_job_and_existing_worker_are_shared(tmp_path):
    occupied=threading.Event(); release=threading.Event(); entered=threading.Event()
    def block(): occupied.set(); release.wait(5)
    def runner(scan,out,ids): entered.set(); fake_result(out,[1,3,6])
    app=create_app(tmp_path,da3_runner=runner); scan=make_scan(app); other=make_scan(app)
    with TestClient(app) as client:
        app.state.reconstruction.executor.submit(block); assert occupied.wait(2)
        url=f'/api/scans/{scan}/da3-reconstruction'
        try:
            first=client.post(url,json={'frameIndices':[]}); assert first.status_code==202
            assert client.get(url).json()['status']=='queued' and not entered.wait(.1)
            assert client.post(f'/api/scans/{other}/da3-reconstruction',json={}).status_code==409
        finally: release.set()
        assert wait_for(client,url)['status']=='completed'


def test_incomplete_result_fails_and_retry_does_not_overwrite(tmp_path):
    calls=[]
    def runner(scan,out,ids):
        calls.append(out); out.mkdir()
        (out/'sentinel').write_text('preserve')
    app=create_app(tmp_path,da3_runner=runner); scan=make_scan(app)
    with TestClient(app) as client:
        url=f'/api/scans/{scan}/da3-reconstruction'
        client.post(url,json={'frameIndices':[1,3,6]})
        first=wait_for(client,url); assert first['status']=='failed' and first['pointCloudUrl'] is None
        assert client.get(f"{url}/{first['jobId']}/point-cloud").status_code==404
        client.post(url,json={'frameIndices':[2,4,6]})
        assert wait_for(client,url)['status']=='failed'
    assert len(calls)==2 and calls[0]!=calls[1] and all((out/'sentinel').read_text()=='preserve' for out in calls)


def test_recovery_reconciles_latest_and_retains_complete_run(tmp_path):
    import uuid
    app=create_app(tmp_path); scan=make_scan(app); job=str(uuid.uuid4())
    root=tmp_path/scan/'da3-reconstruction-runs'/job; root.mkdir(parents=True)
    fake_result(root/'result',[1,3,6])
    old={'status':'running','message':'old','jobId':job,'frameIndices':[1,3,6],'pointCloudUrl':None}
    # Simulate crash after per-job completion was saved but before latest was updated.
    completed={**old,'status':'completed'}
    (root/'status.json').write_text(json.dumps(completed)); (tmp_path/scan/'da3-reconstruction.json').write_text(json.dumps(old))
    with TestClient(app) as client:
        state=client.get(f'/api/scans/{scan}/da3-reconstruction').json()
        assert state['status']=='completed' and state['frameIndices']==[1,3,6]
        assert client.get(state['pointCloudUrl']).status_code==200


def test_run_limit_keeps_existing_outputs(tmp_path):
    import uuid
    app=create_app(tmp_path); scan=make_scan(app)
    root=tmp_path/scan/'da3-reconstruction-runs'
    for _ in range(20):
        d=root/str(uuid.uuid4()); d.mkdir(parents=True); (d/'sentinel').write_text('keep')
    with TestClient(app) as client:
        response=client.post(f'/api/scans/{scan}/da3-reconstruction',json={})
        assert response.status_code==409 and '上限' in response.json()['detail']
    assert len(list(root.glob('*/sentinel')))==20


def test_history_lists_only_intact_completed_runs_without_changing_latest(tmp_path):
    import os
    import uuid
    app=create_app(tmp_path, da3_runner=lambda scan,out,ids:fake_result(out,ids or [1,3,6]))
    scan=make_scan(app); other=make_scan(app)
    with TestClient(app) as client:
        url=f'/api/scans/{scan}/da3-reconstruction'
        assert client.get(url+'/history').json()=={'jobs':[]}
        a=client.post(url,json={'frameIndices':[1,3,6]}); assert a.status_code==202
        first=wait_for(client,url); assert first['status']=='completed'
        # The manager releases its single active slot immediately after saving.
        for _ in range(30):
            b=client.post(url,json={'frameIndices':[2,4,7]})
            if b.status_code==202: break
            assert b.status_code==409; time.sleep(.01)
        assert b.status_code==202
        second=wait_for(client,url); assert second['status']=='completed'
        root=tmp_path/scan/'da3-reconstruction-runs'
        # Exercise deterministic ordering independent of filesystem clock granularity.
        os.utime(root/first['jobId']/'result'/'manifest.json',ns=(1_000_000_000,1_000_000_000))
        os.utime(root/second['jobId']/'result'/'manifest.json',ns=(2_000_000_000,2_000_000_000))
        state_before=client.get(url).json()
        result=client.get(url+'/history'); assert result.status_code==200
        jobs=result.json()['jobs']; assert [x['jobId'] for x in jobs]==[second['jobId'],first['jobId']]
        assert [x['frameIndices'] for x in jobs]==[[2,4,7],[1,3,6]]
        assert all(set(x)=={'jobId','frameIndices','status','pointCloudUrl'} and x['status']=='completed' for x in jobs)
        assert all(client.get(x['pointCloudUrl']).status_code==200 for x in jobs)
        assert client.get(url).json()==state_before
        assert client.get(f'/api/scans/{other}/da3-reconstruction/history').json()=={'jobs':[]}
        assert client.get('/api/scans/not-a-uuid/da3-reconstruction/history').status_code==404
        # Incomplete results and forged statuses must never appear or be downloadable.
        (root/first['jobId']/'result'/'combined.ply').write_bytes(b'bad')
        forged=root/str(uuid.uuid4()); forged.mkdir(); (forged/'status.json').write_text('{"status":"completed"}')
        assert [x['jobId'] for x in client.get(url+'/history').json()['jobs']]==[second['jobId']]
        assert client.get(first['pointCloudUrl']).status_code==404
