"""DA3 reconstruction's coordinate, selection and publication invariants."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('reconstruct_da3', SCRIPTS / 'reconstruct_da3.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def fixture(count=4):
    frames = []
    for i in range(count):
        pose = np.eye(4); pose[0,3] = i * .04
        frames.append({'videoTime':i*.5, 'trackingState':'normal', 'imageWidth':8, 'imageHeight':6,
                       'intrinsics':[[10.,0,4.],[0,10.,3.],[0,0,1.]], 'cameraToWorld':pose.tolist()})
    return {'schemaVersion':1, 'coordinateSystem':'arkit-world-y-up-meters',
            'imageCoordinates':'captured-image-pixels', 'matrixLayout':'row-major', 'frames':frames}


class RunnerTests(unittest.TestCase):
    def test_manual_selection_and_guards(self):
        meta = fixture()
        self.assertEqual(runner.choose_indices(meta, [0,1,3]), [0,1,3])
        for invalid in ([0,1], [0,0,2], [3,2,1], [0,1,8]):
            with self.assertRaises(ValueError): runner.choose_indices(meta, invalid)
        meta['frames'][1]['trackingState'] = 'limited'
        with self.assertRaises(ValueError): runner.choose_indices(meta, [0,1,3])
        meta = fixture(); meta['coordinateSystem'] = 'other'
        with self.assertRaises(ValueError): runner.choose_indices(meta, [0,1,3])
        meta = fixture()
        for f in meta['frames']: f['cameraToWorld'][0][3] = 0
        with self.assertRaises(ValueError): runner.choose_indices(meta, [0,1,3])

    def test_automatic_selection_uses_real_frame_indices(self):
        meta = fixture(120)
        for i, frame in enumerate(meta['frames']): frame['videoTime'] = i*.05
        indices = runner.choose_indices(meta, None)
        self.assertTrue(3 <= len(indices) <= 5)
        self.assertEqual(indices, sorted(set(indices)))
        self.assertTrue(all(meta['frames'][i]['trackingState'] == 'normal' for i in indices))

    def test_arkit_to_opencv_pose_roundtrip(self):
        t = np.eye(4); t[:3,:3] = [[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]]; t[:3,3] = [.2,-.4,.6]
        e = runner.opencv_world_to_camera(t)
        np.testing.assert_allclose(np.linalg.inv(e), t @ np.diag([1.,-1.,-1.,1.]))

    def test_prediction_camera_and_depth_validation(self):
        frames = fixture()['frames'][:3]
        class Prediction: pass
        p = Prediction(); p.depth = np.ones((3,6,8), dtype=np.float32)
        p.intrinsics = np.asarray([f['intrinsics'] for f in frames])
        p.extrinsics = np.asarray([runner.opencv_world_to_camera(np.asarray(f['cameraToWorld']))[:3] for f in frames])
        runner.check_prediction(p, frames, 8, 6)
        p.intrinsics[0,0,2] += 10
        with self.assertRaises(ValueError): runner.check_prediction(p, frames, 8, 6)
        p.intrinsics[0,0,2] -= 10; p.extrinsics[0,0,3] += .1
        with self.assertRaises(ValueError): runner.check_prediction(p, frames, 8, 6)
        p.extrinsics[0,0,3] -= .1; p.depth[0,:,:] = np.nan
        with self.assertRaises(ValueError): runner.check_prediction(p, frames, 8, 6)

    def test_exclusive_publication_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d); staging = base/'stage'; staging.mkdir()
            (staging/'combined.ply').write_bytes(b'ply'); (staging/'manifest.json').write_text('{}')
            existing = base/'existing'; existing.mkdir(); (existing/'keep').write_text('keep')
            with self.assertRaises(FileExistsError): runner.publish_files(staging, existing)
            self.assertEqual((existing/'keep').read_text(), 'keep')
            out = base/'result'; runner.publish_files(staging, out)
            self.assertEqual((out/'combined.ply').read_bytes(), b'ply')
            self.assertEqual(json.loads((out/'manifest.json').read_text()), {})
            real_link = runner.os.link; calls = []
            def fail_second(src, dest):
                calls.append(dest)
                if len(calls) == 2: raise OSError('injected failure')
                real_link(src, dest)
            fail_out = base/'fail'
            with mock.patch.object(runner.os, 'link', side_effect=fail_second):
                with self.assertRaises(OSError): runner.publish_files(staging, fail_out)
            self.assertFalse(fail_out.exists())


if __name__ == '__main__': unittest.main()
