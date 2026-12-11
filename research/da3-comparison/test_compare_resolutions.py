import tempfile
import unittest
from pathlib import Path

import numpy as np
import compare_resolutions as compare
from pointcloud_comparison import world_points


class ResolutionGeometryTests(unittest.TestCase):
    def setUp(self):
        self.rotation = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        pose = np.eye(4); pose[:3, :3] = self.rotation; pose[:3, 3] = [0.2, -0.4, 0.6]
        self.frame = {'cameraToWorld': pose.tolist(), 'intrinsics': [[100., 0., 3.], [0., 120., 2.], [0., 0., 1.]]}

    def test_scaled_intrinsics_and_pose(self):
        K, E = compare.expected_camera(self.frame, 8, 6, 4, 3)
        np.testing.assert_allclose(K, [[50., 0., 1.5], [0., 60., 1.], [0., 0., 1.]])
        pose = np.asarray(self.frame['cameraToWorld'])
        expanded = np.eye(4); expanded[:3] = E
        np.testing.assert_allclose(np.linalg.inv(expanded), pose @ np.diag([1., -1., -1., 1.]))

    def test_unprojection_reprojects_to_original_pixel(self):
        K, E = compare.expected_camera(self.frame, 8, 6, 4, 3)
        d = np.full((3, 4), 2., dtype=np.float32)
        points = world_points(d, K, E)
        cam = E[:, :3] @ points.T + E[:, 3:4]
        proj = K @ cam; y, x = np.indices(d.shape)
        np.testing.assert_allclose(proj[:2]/proj[2:], np.stack([x.ravel(), y.ravel()]), atol=1e-5)

    def test_bad_pose_rejected(self):
        self.frame['cameraToWorld'][0][0] = 5.
        with self.assertRaises(ValueError): compare.expected_camera(self.frame, 8, 6, 4, 3)

    def test_no_pickle_and_ordered_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'data.npz'
            values = {'depth': np.ones((2, 3, 4)), 'intrinsics': np.tile(np.eye(3), (2, 1, 1)),
                      'extrinsics': np.zeros((2, 3, 4)), 'frame_indices': np.array([2, 1])}
            np.savez(path, **values)
            with self.assertRaises(ValueError): compare.load_run(path)
            values['frame_indices'] = np.array([1, 2]); np.savez(path, **values)
            self.assertEqual(compare.load_run(path)['ids'], [1, 2])

    def test_depth_filter_and_intrinsics_mismatch(self):
        K, E = compare.expected_camera(self.frame, 8, 6, 4, 3)
        run = {'depth': np.array([[[1., 1., 1., 1.], [1., np.nan, .01, 22.], [1., 1., 1., 1.]]]),
               'K': np.array([K]), 'E': np.array([E]), 'ids': [0], 'processed': None}
        image = np.zeros((6, 8, 3), dtype=np.uint8)
        cloud, counts = compare.build_cloud(run, [self.frame], [image], 8, 6)
        self.assertEqual(counts, [9]); self.assertEqual(cloud[0].shape, (9, 3))
        run['K'][0, 0, 2] += 5
        with self.assertRaises(ValueError): compare.build_cloud(run, [self.frame], [image], 8, 6)


if __name__ == '__main__':
    unittest.main()
