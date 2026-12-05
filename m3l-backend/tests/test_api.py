import json

from fastapi.testclient import TestClient

from m3l_backend.main import create_app


def _clip(samples=None) -> str:
    body = {
        "startedAt": "2026-12-05T03:00:00Z",
        "endedAt": "2026-12-05T03:00:01.500Z",
        "coordinateSystem": "arkit-world-y-up-meters",
        "samples": samples
        if samples is not None
        else [
            {
                "t": 0.0,
                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                "orientation": {"pitch": 0.0, "yaw": 0.1, "roll": 0.0},
                "rotationRate": {"x": 0.0, "y": 0.0, "z": 0.0},
                "acceleration": {"x": 0.0, "y": 9.8, "z": 0.0},
                "linearAcceleration": {"x": 0.0, "y": 0.0, "z": 0.0},
                "tracking": "normal",
            },
            {
                "t": 1.5,
                "position": {"x": 0.2, "y": 0.0, "z": -0.4},
                "orientation": {"pitch": 0.0, "yaw": 0.4, "roll": 0.0},
                "rotationRate": {"x": 0.0, "y": 0.2, "z": 0.0},
                "acceleration": {"x": 0.1, "y": 9.7, "z": 0.0},
                "linearAcceleration": {"x": 0.1, "y": -0.1, "z": 0.0},
                "tracking": "normal",
            },
        ],
    }
    return json.dumps(body)


def test_upload_and_read_back(tmp_path):
    client = TestClient(create_app(tmp_path))
    video = b"fake-video-bytes"

    created = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", video, "video/mp4")},
        data={"motion": _clip()},
    )
    assert created.status_code == 200
    body = created.json()
    assert body["durationSec"] == 1.5
    assert body["sampleCount"] == 2

    listed = client.get("/api/scans")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [body["id"]]

    detail = client.get(f"/api/scans/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["videoUrl"] == f"/api/scans/{body['id']}/video"

    saved_video = client.get(body["videoUrl"])
    assert saved_video.status_code == 200
    assert saved_video.content == video
    assert saved_video.headers["content-type"].startswith("video/mp4")

    saved_motion = client.get(body["motionUrl"])
    assert saved_motion.status_code == 200
    motion = saved_motion.json()
    assert motion["coordinateSystem"] == "arkit-world-y-up-meters"
    assert motion["samples"][1]["position"] == {"x": 0.2, "y": 0.0, "z": -0.4}


def test_missing_video_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    response = client.post("/api/scans", data={"motion": _clip()})
    assert response.status_code == 422


def test_invalid_motion_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    broken = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": "{not-json"},
    )
    assert broken.status_code == 422

    empty_samples = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": _clip(samples=[])},
    )
    assert empty_samples.status_code == 422
    assert client.get("/api/scans").json() == []


def test_arcore_coordinate_system_is_stored(tmp_path):
    client = TestClient(create_app(tmp_path))
    motion = json.loads(_clip())
    motion["coordinateSystem"] = "arcore-world-y-up-meters"
    created = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": json.dumps(motion)},
    )
    assert created.status_code == 200
    saved = client.get(created.json()["motionUrl"])
    assert saved.json()["coordinateSystem"] == "arcore-world-y-up-meters"


def test_empty_video_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"", "video/mp4")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422


def test_preview_page_opens(tmp_path):
    client = TestClient(create_app(tmp_path))
    page = client.get("/")
    assert page.status_code == 200
    assert 'id="video"' in page.text
    assert 'id="view"' in page.text
    assert "/static/preview.js" in page.text

    script = client.get("/static/preview.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    scene = client.get("/static/scene.js")
    assert scene.status_code == 200
    vendor = client.get("/static/vendor/three.module.js")
    assert vendor.status_code == 200
    assert "javascript" in vendor.headers["content-type"]
    controls = client.get("/static/vendor/addons/controls/OrbitControls.js")
    assert controls.status_code == 200

    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    assert "/api/scans" in spec.json()["paths"]


def _frame_metadata():
    return {
        "schemaVersion": 1,
        "coordinateSystem": "arkit-world-y-up-meters",
        "imageCoordinates": "captured-image-pixels",
        "matrixLayout": "row-major",
        "videoTrackTransform": [1, 0, 0, 1, 0, 0],
        "frames": [
            {
                "timestamp": 123.0,
                "videoTime": 0.0,
                "imageWidth": 1920,
                "imageHeight": 1440,
                "intrinsics": [[1000, 0, 960], [0, 1000, 720], [0, 0, 1]],
                "cameraToWorld": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                "trackingState": "normal",
                "trackingReason": None,
            }
        ],
    }


def test_frame_metadata_upload_and_old_scan_compatibility(tmp_path):
    client = TestClient(create_app(tmp_path))
    video = ("scan.mp4", b"video", "video/mp4")
    old = client.post("/api/scans", files={"video": video}, data={"motion": _clip()})
    assert old.status_code == 200
    assert old.json()["frameMetadataUrl"] is None
    assert client.get(f"/api/scans/{old.json()['id']}/frame-metadata").status_code == 404

    # Old persisted meta.json files predate the optional URL field.
    meta_path = tmp_path / old.json()["id"] / "meta.json"
    old_meta = json.loads(meta_path.read_text())
    old_meta.pop("frameMetadataUrl")
    meta_path.write_text(json.dumps(old_meta))
    assert client.get(f"/api/scans/{old.json()['id']}").json()["frameMetadataUrl"] is None

    metadata = _frame_metadata()
    created = client.post(
        "/api/scans",
        files={"video": video, "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert created.status_code == 200
    url = created.json()["frameMetadataUrl"]
    assert url == f"/api/scans/{created.json()['id']}/frame-metadata"
    assert client.get(url).json() == metadata
    assert client.get(f"/api/scans/{created.json()['id']}").json()["frameMetadataUrl"] == url


def test_arcore_frame_metadata_is_stored(tmp_path):
    client = TestClient(create_app(tmp_path))
    metadata = _frame_metadata()
    metadata["coordinateSystem"] = "arcore-world-y-up-meters"
    motion = json.loads(_clip())
    motion["coordinateSystem"] = "arcore-world-y-up-meters"
    created = client.post(
        "/api/scans",
        files={
            "video": ("scan.mp4", b"video", "video/mp4"),
            "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json"),
        },
        data={"motion": json.dumps(motion)},
    )
    assert created.status_code == 200
    assert created.json()["frameMetadataUrl"] == f"/api/scans/{created.json()['id']}/frame-metadata"
    assert client.get(created.json()["frameMetadataUrl"]).json() == metadata

    metadata["coordinateSystem"] = "custom-world"
    rejected = client.post(
        "/api/scans",
        files={
            "video": ("scan.mp4", b"video", "video/mp4"),
            "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json"),
        },
        data={"motion": json.dumps(motion)},
    )
    assert rejected.status_code == 422


def test_bad_frame_metadata_rejected_without_creating_scan(tmp_path):
    client = TestClient(create_app(tmp_path))
    metadata = _frame_metadata()
    metadata["frames"][0]["cameraToWorld"] = [[1]]
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4"),
               "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422
    assert client.get("/api/scans").json() == []

    metadata = _frame_metadata()
    metadata["frames"].append(metadata["frames"][0].copy())
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4"),
               "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422
    assert client.get("/api/scans").json() == []


def _write_fake_reconstruction(output_dir):
    output_dir.mkdir()
    frames = []
    for index in range(3):
        name = f'frame_{index:03d}.ply'
        (output_dir / name).write_bytes(b'frame')
        frames.append({'pointCount': 1, 'ply': name})
    manifest = {'automaticSelection': {'selectedFrameCount': 3}, 'frameResults': frames}
    (output_dir / 'manifest.json').write_text(json.dumps(manifest))
    header = (b'ply\nformat binary_little_endian 1.0\nelement vertex 3\n'
              b'property float x\nproperty float y\nproperty float z\n'
              b'property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n')
    ply = header + bytes(45)
    (output_dir / 'combined.ply').write_bytes(ply)
    return ply


def _wait_for_status(client, scan_id, desired):
    import time
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = client.get(f"/api/scans/{scan_id}/reconstruction").json()
        if state["status"] in desired:
            return state
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {desired}: {state}")


def test_reconstruction_runs_in_background_and_downloads(tmp_path):
    import threading
    started, release = threading.Event(), threading.Event()

    def fake_runner(scan_dir, output_dir):
        assert (scan_dir / "video.mp4").is_file()
        assert (scan_dir / "frame_metadata.json").is_file()
        started.set()
        if not release.wait(5):
            raise RuntimeError('test did not release worker')
        _write_fake_reconstruction(output_dir)

    with TestClient(create_app(tmp_path, reconstruction_runner=fake_runner)) as client:
        try:
            response = client.post('/api/scans',
                files={'video': ('scan.mp4', b'video', 'video/mp4'),
                       'frame_metadata': ('frames.json', json.dumps(_frame_metadata()), 'application/json')},
                data={'motion': _clip()})
            assert response.status_code == 200
            scan_id = response.json()['id']
            assert started.wait(2), 'worker did not start'
            assert client.get(f'/api/scans/{scan_id}/reconstruction').json()['status'] == 'running'
            assert client.post(f'/api/scans/{scan_id}/reconstruction').status_code == 409
            assert client.get(f'/api/scans/{scan_id}/reconstruction/point-cloud').status_code == 404
        finally:
            release.set()
        state = _wait_for_status(client, scan_id, {'completed', 'failed'})
        assert state['status'] == 'completed', state
        assert state['pointCloudUrl'] == f'/api/scans/{scan_id}/reconstruction/point-cloud'
        assert client.get(state['pointCloudUrl']).content.startswith(b'ply\nformat binary_little_endian')
        assert client.post(f'/api/scans/{scan_id}/reconstruction').status_code == 409


def test_old_scan_is_not_auto_reconstructed(tmp_path):
    def unexpected_runner(*_args):
        raise AssertionError('old scan must not start a reconstruction')

    with TestClient(create_app(tmp_path, reconstruction_runner=unexpected_runner)) as client:
        response = client.post('/api/scans', files={'video': ('x.mp4', b'video', 'video/mp4')}, data={'motion': _clip()})
        scan_id = response.json()['id']
        state = client.get(f'/api/scans/{scan_id}/reconstruction').json()
        assert state['status'] == 'unavailable'
        assert state['pointCloudUrl'] is None
        assert client.post(f'/api/scans/{scan_id}/reconstruction').status_code == 409
        assert client.get('/api/scans/invalid/reconstruction').status_code == 404


def test_failure_is_persisted_and_can_be_retried(tmp_path):
    calls = []
    def runner(scan_dir, output_dir):
        calls.append(scan_dir)
        if len(calls) == 1:
            raise RuntimeError('示例重建错误')
        _write_fake_reconstruction(output_dir)

    with TestClient(create_app(tmp_path, reconstruction_runner=runner)) as client:
        response = client.post('/api/scans',
            files={'video': ('scan.mp4', b'video', 'video/mp4'),
                   'frame_metadata': ('frames.json', json.dumps(_frame_metadata()), 'application/json')},
            data={'motion': _clip()})
        scan_id = response.json()['id']
        state = _wait_for_status(client, scan_id, {'failed'})
        assert '示例重建错误' in state['message']
        assert state['pointCloudUrl'] is None
        assert client.post(f'/api/scans/{scan_id}/reconstruction').status_code == 202
        state = _wait_for_status(client, scan_id, {'completed'})
        assert state['pointCloudUrl'].endswith('/reconstruction/point-cloud')


def test_restart_marks_running_job_interrupted(tmp_path):
    from m3l_backend.schemas import MotionClip
    app = create_app(tmp_path, reconstruction_runner=lambda *_: None)
    scan = app.state.store.create(b'video', MotionClip.model_validate_json(_clip()), json.dumps(_frame_metadata()).encode())
    status_path = tmp_path / scan.id / 'reconstruction.json'
    status_path.write_text(json.dumps({'status': 'running', 'message': 'working', 'pointCloudUrl': None}))
    with TestClient(app) as client:
        state = client.get(f'/api/scans/{scan.id}/reconstruction').json()
        assert state['status'] == 'failed'
        assert '中断' in state['message']
        assert state['pointCloudUrl'] is None


def test_jobs_are_serial_and_duplicate_start_rejected(tmp_path):
    import threading
    import time
    first_started, release = threading.Event(), threading.Event()
    calls = []

    def runner(scan_dir, output_dir):
        calls.append(scan_dir.name)
        if len(calls) == 1:
            first_started.set()
            if not release.wait(5):
                raise RuntimeError('test did not release worker')
        _write_fake_reconstruction(output_dir)

    with TestClient(create_app(tmp_path, reconstruction_runner=runner)) as client:
        ids = []
        try:
            for _ in range(2):
                result = client.post('/api/scans',
                    files={'video': ('scan.mp4', b'video', 'video/mp4'),
                           'frame_metadata': ('frames.json', json.dumps(_frame_metadata()), 'application/json')},
                    data={'motion': _clip()})
                ids.append(result.json()['id'])
                if len(ids) == 1:
                    assert first_started.wait(2)
            state = client.get(f'/api/scans/{ids[1]}/reconstruction').json()
            assert state['status'] == 'queued'
            assert client.post(f'/api/scans/{ids[1]}/reconstruction').status_code == 409
            assert calls == [ids[0]]
        finally:
            release.set()
        for scan_id in ids:
            assert _wait_for_status(client, scan_id, {'completed', 'failed'})['status'] == 'completed'
        assert calls == ids


def test_failed_job_does_not_overwrite_existing_output(tmp_path):
    def runner(scan_dir, output_dir):
        output_dir.mkdir()
        (output_dir / 'combined.ply').write_bytes(b'unverified output')
        raise RuntimeError('failed before completion')

    with TestClient(create_app(tmp_path, reconstruction_runner=runner)) as client:
        result = client.post('/api/scans',
            files={'video': ('scan.mp4', b'video', 'video/mp4'),
                   'frame_metadata': ('frames.json', json.dumps(_frame_metadata()), 'application/json')},
            data={'motion': _clip()})
        scan_id = result.json()['id']
        assert _wait_for_status(client, scan_id, {'failed'})['status'] == 'failed'
        assert client.get(f'/api/scans/{scan_id}/reconstruction/point-cloud').status_code == 404
        assert client.post(f'/api/scans/{scan_id}/reconstruction').status_code == 409
        assert (tmp_path / scan_id / 'video.mp4').read_bytes() == b'video'
        assert (tmp_path / scan_id / 'reconstruction-result' / 'combined.ply').read_bytes() == b'unverified output'


def test_restart_recovers_only_complete_atomically_published_result(tmp_path):
    from m3l_backend.schemas import MotionClip
    app = create_app(tmp_path, reconstruction_runner=lambda *_: None)
    clip = MotionClip.model_validate_json(_clip())
    complete = app.state.store.create(b'video', clip, json.dumps(_frame_metadata()).encode())
    truncated = app.state.store.create(b'video', clip, json.dumps(_frame_metadata()).encode())
    for scan in (complete, truncated):
        path = tmp_path / scan.id / 'reconstruction.json'
        path.write_text(json.dumps({'status': 'running', 'message': 'working', 'pointCloudUrl': None}))
        _write_fake_reconstruction(tmp_path / scan.id / 'reconstruction-result')
    (tmp_path / truncated.id / 'reconstruction-result' / 'combined.ply').write_bytes(b'ply\n')
    with TestClient(app) as client:
        restored = client.get(f'/api/scans/{complete.id}/reconstruction').json()
        assert restored['status'] == 'completed'
        assert client.get(restored['pointCloudUrl']).status_code == 200
        assert client.get(f'/api/scans/{truncated.id}/reconstruction').json()['status'] == 'failed'
        assert client.get(f'/api/scans/{truncated.id}/reconstruction/point-cloud').status_code == 404
        assert client.post(f'/api/scans/{truncated.id}/reconstruction').status_code == 409


def test_shutdown_waits_for_running_and_cancels_queued_jobs(tmp_path):
    import threading
    from m3l_backend.reconstruction import ReconstructionManager
    from m3l_backend.schemas import MotionClip
    from m3l_backend.store import ScanStore

    started, release = threading.Event(), threading.Event()
    def runner(_scan_dir, output_dir):
        started.set()
        if not release.wait(5):
            raise RuntimeError('test did not release worker')
        _write_fake_reconstruction(output_dir)

    store = ScanStore(tmp_path)
    clip = MotionClip.model_validate_json(_clip())
    scans = [store.create(b'video', clip, json.dumps(_frame_metadata()).encode()) for _ in range(2)]
    manager = ReconstructionManager(store, runner=runner)
    manager.submit(scans[0].id)
    assert started.wait(2)
    manager.submit(scans[1].id)
    worker = threading.Thread(target=manager.shutdown)
    worker.start()
    try:
        worker.join(.05)
        assert worker.is_alive(), 'shutdown should wait for active reconstruction'
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert manager.status(scans[0].id).status == 'completed'
    assert manager.status(scans[1].id).status == 'queued'
    restarted = ReconstructionManager(store, runner=runner)
    try:
        restarted.recover_interrupted()
        assert restarted.status(scans[1].id).status == 'failed'
    finally:
        restarted.shutdown()
