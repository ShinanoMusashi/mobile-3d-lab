"""API contract, validation, isolation and incomplete-output checks."""
import json
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient
from m3l_backend.main import create_app
from m3l_backend.schemas import MotionClip

PNG = b'\x89PNG\r\n\x1a\nfixture'

def create_scan(app, tmp_path, *, with_metadata=True):
    clip = MotionClip.model_validate({'startedAt':'2026-01-01T00:00:00Z', 'endedAt':'2026-01-01T00:00:02Z', 'samples':[{'t':0.0}]})
    frames = [{'timestamp': float(i), 'videoTime': float(i), 'imageWidth': 160, 'imageHeight': 120, 'intrinsics': [[100,0,80],[0,100,60],[0,0,1]], 'cameraToWorld': [[1,0,0,i/100],[0,1,0,0],[0,0,1,0],[0,0,0,1]], 'trackingState': 'normal'} for i in range(8)]
    metadata = {'schemaVersion':1, 'coordinateSystem':'arkit-world-y-up-meters', 'imageCoordinates':'captured-image-pixels', 'matrixLayout':'row-major', 'videoTrackTransform':[1,0,0,1,0,0], 'frames':frames}
    return app.state.store.create(b'video', clip, json.dumps(metadata).encode() if with_metadata else None).id


def await_state(client, path):
    for _ in range(100):
        state = client.get(path).json()
        if state['status'] in ('completed', 'failed'):
            return state
        time.sleep(.02)
    raise AssertionError('diagnostic did not finish')


def test_trajectory_job_isolated_and_downloadable(tmp_path, monkeypatch):
    calls = []
    def runner(scan, out, *, start_index, end_index, polygon):
        calls.append((scan, start_index, end_index, polygon))
        summary = {'seedCount': 3, 'survivedCount': 2, 'limitations': ['candidate only']}
        (out/'summary.json').write_text(json.dumps(summary))
        (out/'tracks.png').write_bytes(PNG)
        return summary
    app = create_app(tmp_path, trajectory_runner=runner)
    scan_id = create_scan(app, tmp_path)
    monkeypatch.setattr('m3l_backend.main.get_frame_png', lambda store, scan, index: PNG)
    with TestClient(app) as client:
        prefix = f'/api/scans/{scan_id}/trajectory-diagnostic'
        frame = client.get(prefix + '/frame?index=2')
        assert frame.status_code == 200 and frame.content == PNG
        response = client.post(prefix, json={'startFrame':1, 'endFrame':5, 'polygon':[[10,10],[80,10],[80,80],[10,80]]})
        assert response.status_code == 202
        job_id = response.json()['jobId']
        state = await_state(client, prefix+'/'+job_id)
        assert state['status'] == 'completed'
        assert state['summary']['seedCount'] == 3
        assert client.get(state['artifacts']['tracks.png']).content == PNG
        assert client.get(state['artifacts']['summary.json']).json()['survivedCount'] == 2
        assert client.get(prefix+'/'+job_id+'/artifacts/request.json').status_code == 404
        assert client.get(prefix+'/not-a-uuid').status_code == 404
        assert calls[0][1:3] == (1,5)
        assert not (tmp_path/scan_id/'reconstruction-result').exists()


def test_validation_and_scan_isolation(tmp_path):
    app = create_app(tmp_path, trajectory_runner=lambda *a, **k: {})
    first = create_scan(app, tmp_path)
    second = create_scan(app, tmp_path, with_metadata=False)
    with TestClient(app) as client:
        url = f'/api/scans/{first}/trajectory-diagnostic'
        for body in [
            {'startFrame':1,'endFrame':2,'polygon':[[1,1],[40,1],[40,40]]},
            {'startFrame':1,'endFrame':5,'polygon':[[1,1],[200,1],[40,40]]},
            {'startFrame':1,'endFrame':50,'polygon':[[1,1],[40,1],[40,40]]},
            {'startFrame':1,'endFrame':5,'polygon':[[1,1],[2,2],[3,3]]},
            {'startFrame':1,'endFrame':5,'polygon':[[1,1],[40,1],[40,40]], 'extra':'x'},
        ]:
            assert client.post(url, json=body).status_code == 422
        assert client.post(f'/api/scans/{second}/trajectory-diagnostic', json={'startFrame':1,'endFrame':5,'polygon':[[1,1],[40,1],[40,40]]}).status_code == 422
        assert client.get('/api/scans/not-a-uuid/trajectory-diagnostic/frame?index=1').status_code == 404


def test_single_active_job_and_incomplete_output(tmp_path):
    started = threading.Event()
    release = threading.Event()
    def runner(scan, out, **kwargs):
        started.set()
        release.wait(timeout=3)
        return {'unpublished':True}
    app = create_app(tmp_path, trajectory_runner=runner)
    scan_id = create_scan(app, tmp_path)
    with TestClient(app) as client:
        url=f'/api/scans/{scan_id}/trajectory-diagnostic'
        body={'startFrame':1,'endFrame':5,'polygon':[[10,10],[80,10],[80,80],[10,80]]}
        first=client.post(url,json=body)
        assert first.status_code==202 and started.wait(2)
        assert client.post(url,json=body).status_code==409
        release.set()
        state=await_state(client,url+'/'+first.json()['jobId'])
        assert state['status']=='failed' and state['artifacts']=={}
        assert not (tmp_path/scan_id/'trajectory-diagnostics'/first.json()['jobId']/'artifacts.tmp').exists()
        assert client.get(url+'/'+first.json()['jobId']+'/artifacts/tracks.png').status_code==404


def test_frame_preview_checks_pts_before_decode(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from m3l_backend.trajectory_jobs import get_frame_png
    app = create_app(tmp_path)
    scan_id = create_scan(app, tmp_path)
    calls = []
    def run(args, **kwargs):
        calls.append(args[0])
        if args[0] == 'ffprobe':
            info = {'streams':[{'width':160,'height':120}], 'frames':[{'best_effort_timestamp_time':str(i)} for i in range(8)]}
            return SimpleNamespace(stdout=json.dumps(info).encode())
        return SimpleNamespace(stdout=PNG)
    monkeypatch.setattr(subprocess, 'run', run)
    assert get_frame_png(app.state.store, scan_id, 2) == PNG
    assert calls == ['ffprobe','ffmpeg']
    calls.clear()
    path=tmp_path/scan_id/'frame_metadata.json'
    metadata=json.loads(path.read_text())
    metadata['frames'][2]['videoTime']=2.1
    path.write_text(json.dumps(metadata))
    import pytest
    with pytest.raises(ValueError, match='帧时间'):
        get_frame_png(app.state.store, scan_id, 2)
    assert calls == ['ffprobe']


def test_diagnostics_share_reconstruction_worker(tmp_path):
    occupied=threading.Event()
    release=threading.Event()
    diagnostic_started=threading.Event()
    def blocker():
        occupied.set()
        release.wait(timeout=3)
    def runner(scan,out,**kwargs):
        diagnostic_started.set()
        result={'seedCount':1}
        (out/'summary.json').write_text(json.dumps(result))
        (out/'tracks.png').write_bytes(PNG)
        return result
    app=create_app(tmp_path,trajectory_runner=runner)
    scan_id=create_scan(app,tmp_path)
    with TestClient(app) as client:
        app.state.reconstruction.executor.submit(blocker)
        assert occupied.wait(2)
        url=f'/api/scans/{scan_id}/trajectory-diagnostic'
        result=client.post(url,json={'startFrame':1,'endFrame':5,'polygon':[[10,10],[80,10],[80,80]]})
        assert result.status_code==202
        assert not diagnostic_started.wait(.1)
        assert client.get(url+'/'+result.json()['jobId']).json()['status']=='queued'
        release.set()
        assert await_state(client,url+'/'+result.json()['jobId'])['status']=='completed'


def test_preview_decodes_at_most_two_frames_concurrently(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    started = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    count = 0
    def blocked(store, scan_id, index):
        nonlocal count
        with lock:
            count += 1
            if count == 2:
                started.set()
        release.wait(timeout=4)
        return PNG
    app=create_app(tmp_path)
    scan_id=create_scan(app,tmp_path)
    monkeypatch.setattr('m3l_backend.main.get_frame_png',blocked)
    with TestClient(app) as client:
        url=f'/api/scans/{scan_id}/trajectory-diagnostic/frame?index=1'
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(client.get,url) for _ in range(2)]
            try:
                assert started.wait(2)
                busy=client.get(url)
                assert busy.status_code==429 and '稍后' in busy.json()['detail']
            finally:
                release.set()
            assert [f.result().status_code for f in futures]==[200,200]
        assert client.get(url).status_code==200


def test_job_limit_does_not_delete_results(tmp_path):
    from uuid import uuid4
    app=create_app(tmp_path, trajectory_runner=lambda *args, **kwargs: {})
    scan_id=create_scan(app,tmp_path)
    root=tmp_path/scan_id/'trajectory-diagnostics'
    for _ in range(30):
        job=root/str(uuid4())
        job.mkdir(parents=True)
        (job/'sentinel').write_text('keep')
    with TestClient(app) as client:
        url=f'/api/scans/{scan_id}/trajectory-diagnostic'
        body={'startFrame':1,'endFrame':5,'polygon':[[10,10],[80,10],[80,80]]}
        response=client.post(url,json=body)
        assert response.status_code==409 and '30' in response.json()['detail']
        assert len(list(root.glob('*/sentinel')))==30


def test_existing_temporary_path_is_not_removed(tmp_path):
    occupied=threading.Event()
    release=threading.Event()
    def blocker():
        occupied.set()
        release.wait(timeout=3)
    app=create_app(tmp_path,trajectory_runner=lambda *args, **kwargs: {})
    scan_id=create_scan(app,tmp_path)
    with TestClient(app) as client:
        app.state.reconstruction.executor.submit(blocker)
        assert occupied.wait(2)
        url=f'/api/scans/{scan_id}/trajectory-diagnostic'
        response=client.post(url,json={'startFrame':1,'endFrame':5,'polygon':[[10,10],[80,10],[80,80]]})
        job=tmp_path/scan_id/'trajectory-diagnostics'/response.json()['jobId']
        temporary=job/'artifacts.tmp'
        temporary.mkdir()
        (temporary/'sentinel').write_text('keep')
        release.set()
        assert await_state(client,url+'/'+response.json()['jobId'])['status']=='failed'
        assert (temporary/'sentinel').read_text()=='keep'
