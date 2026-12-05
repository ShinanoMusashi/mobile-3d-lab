"""Tests for offline scan reconstruction selection and result publication."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'reconstruct_scan.py'
spec = importlib.util.spec_from_file_location('reconstruct_scan', SCRIPT)
reconstruction = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reconstruction)


def metadata(duration=10, speed=0.08):
    frames = []
    for i in range(duration * 10 + 1):
        t = i / 10
        frames.append({'videoTime': t, 'trackingState': 'normal',
                       'cameraToWorld': [[1, 0, 0, t * speed], [0, 1, 0, 0],
                                         [0, 0, 1, 0], [0, 0, 0, 1]]})
    return {'schemaVersion': 1, 'coordinateSystem': 'arkit-world-y-up-meters',
            'imageCoordinates': 'captured-image-pixels', 'matrixLayout': 'row-major',
            'frames': frames}


def test_frame_selection_respects_stable_tracking_and_translation():
    data = metadata()
    data['frames'][0]['trackingState'] = 'limited'
    selected = reconstruction.select_frames(data)
    assert 3 <= len(selected) <= 5
    assert selected[0]['videoTime'] >= 1.1
    assert all(frame['trackingState'] == 'normal' for frame in selected)
    for first, second in zip(selected, selected[1:]):
        assert second['videoTime'] - first['videoTime'] >= 0.5
        assert second['cameraToWorld'][0][3] - first['cameraToWorld'][0][3] >= 0.03


def test_fails_if_tracking_or_motion_is_insufficient():
    with pytest.raises(ValueError, match='正常追踪'):
        reconstruction.select_frames(metadata(duration=1))
    with pytest.raises(ValueError, match='平移不足'):
        reconstruction.select_frames(metadata(speed=0))
    data = metadata()
    data['frames'][50]['videoTime'] = data['frames'][49]['videoTime']
    with pytest.raises(ValueError, match='严格递增'):
        reconstruction.select_frames(data)


def test_publish_only_after_success_and_preserve_scan(tmp_path, monkeypatch):
    scan = tmp_path / 'scan'
    scan.mkdir()
    (scan / 'video.mp4').write_bytes(b'original video')
    (scan / 'frame_metadata.json').write_text(json.dumps(metadata()))
    model = tmp_path / 'model'
    model.mkdir()
    for name in ('model.safetensors', 'config.json', 'preprocessor_config.json'):
        (model / name).write_text('placeholder')
    monkeypatch.setattr(reconstruction.shutil, 'which', lambda _: '/fake/ffmpeg')
    output = tmp_path / 'result'

    def fake_stage(command, label):
        if label == '深度估计':
            depth = Path(command[4])
            depth.mkdir()
            for t in command[5:-2]:
                (depth / f'depth_{float(t):.6f}.npy').write_bytes(b'depth')
        else:
            cloud = Path(command[3])
            cloud.mkdir()
            (cloud / 'combined.ply').write_bytes(b'ply')
            (cloud / 'manifest.json').write_text(json.dumps({'frameResults': [
                {'depthFile': command[6]}]}))
    monkeypatch.setattr(reconstruction, 'run_stage', fake_stage)
    reconstruction.reconstruct(scan, output, model)
    assert (output / 'combined.ply').read_bytes() == b'ply'
    result = json.loads((output / 'manifest.json').read_text())
    assert result['frameResults'][0]['depthFile'].startswith('depth/')
    assert (scan / 'video.mp4').read_bytes() == b'original video'
    with pytest.raises(ValueError, match='不能覆盖'):
        reconstruction.reconstruct(scan, output, model)


def test_failure_does_not_publish_partial_output(tmp_path, monkeypatch):
    scan, model = tmp_path / 'scan', tmp_path / 'model'
    scan.mkdir()
    model.mkdir()
    (scan / 'video.mp4').write_bytes(b'video')
    (scan / 'frame_metadata.json').write_text(json.dumps(metadata()))
    for name in ('model.safetensors', 'config.json', 'preprocessor_config.json'):
        (model / name).write_text('placeholder')
    monkeypatch.setattr(reconstruction.shutil, 'which', lambda _: '/fake/ffmpeg')
    monkeypatch.setattr(reconstruction, 'run_stage', lambda *_: (_ for _ in ()).throw(RuntimeError('failed')))
    output = tmp_path / 'result'
    with pytest.raises(RuntimeError, match='failed'):
        reconstruction.reconstruct(scan, output, model)
    assert not output.exists()
    assert not list(tmp_path.glob('.reconstruct-*'))
