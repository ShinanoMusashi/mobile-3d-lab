"""Synthetic tests for offline point-cloud alignment diagnostics."""
import importlib.util
from pathlib import Path
import sys

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('cv2')

scripts = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location('diagnose_point_cloud_alignment', scripts / 'diagnose_point_cloud_alignment.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def pair(count):
    # A global scale 0.5 aligns the inlier pairs; tests are synthetic and do
    # not assert that this scale is appropriate for any real recording.
    return {'mask': np.ones(count, dtype=bool), 'visualInlierCount': count + 2,
            'baseline': .1, 'camera_delta': np.array([-.1, 0., 0.]),
            'direction_delta': np.tile([.2, 0., 0.], (count, 1)),
            'xy1': np.tile([10., 10.], (count, 1)),
            'epipolar': np.full(count, .2), 'angles': np.full(count, 4.)}


def test_default_reports_raw_only_and_preserves_input():
    data = pair(12)
    before = data['direction_delta'].copy()
    output = module.pair_metrics(data, 100, 100)
    assert output['validMatches'] == 12
    assert output['gateResult'] == 'minimum_match_count_passed'
    assert output['rawDistanceMetersMedianP90'] == pytest.approx([.1, .1])
    assert 'experimentalDistanceMetersMedianP90' not in output
    assert [q['validMatches'] for q in output['quadrants']] == [12, 0, 0, 0]
    assert np.array_equal(data['direction_delta'], before)


def test_opt_in_scale_is_a_comparison_only():
    data = pair(12)
    output = module.pair_metrics(data, 100, 100, .5)
    assert output['experimentalDistanceMetersMedianP90'] == pytest.approx([0., 0.], abs=1e-12)
    assert output['rawDistanceMetersMedianP90'] == pytest.approx([.1, .1])


def test_underpopulated_pair_is_explicitly_unavailable():
    output = module.pair_metrics(pair(1), 100, 100)
    assert output['gateResult'] == 'insufficient_matches'
    assert output['validMatches'] == 1
    assert 'rawDistanceMetersMedianP90' not in output


@pytest.mark.parametrize('scale', [0, -1, 'nan', 'inf'])
def test_rejects_invalid_experimental_scale(scale):
    with pytest.raises(ValueError):
        module.validate_scale(scale)


def test_depth_path_must_be_present_inside_result_directory(tmp_path):
    folder = tmp_path / 'result'
    folder.mkdir()
    depth = folder / 'depth_1.000000.npy'
    depth.write_bytes(b'not-read-by-this-test')
    assert module.resolve_depth(folder, {'depthFile': depth.name, 'videoTime': 1.0}) == depth
    with pytest.raises(ValueError, match='outside'):
        module.resolve_depth(folder, {'depthFile': '../depth_1.000000.npy', 'videoTime': 1.0})
    with pytest.raises(ValueError, match='name'):
        module.resolve_depth(folder, {'depthFile': depth.name, 'videoTime': 2.0})
