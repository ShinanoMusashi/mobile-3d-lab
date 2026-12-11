import tempfile
import unittest
from pathlib import Path

import numpy as np
import pointcloud_comparison as cloud


class PointCloudGeometryTests(unittest.TestCase):
    def test_reprojection_with_rotated_translated_camera(self):
        k = np.array([[100., 0., 1.], [0., 110., 1.], [0., 0., 1.]])
        r = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        e = np.column_stack((r, [.2, -.4, .6]))
        depth = np.full((3, 3), 2., dtype=np.float32)
        points = cloud.world_points(depth, k, e)
        camera = r @ points.T + e[:, 3:4]
        pixels = k @ camera
        y, x = np.indices(depth.shape)
        np.testing.assert_allclose(pixels[:2] / pixels[2:], [x.ravel(), y.ravel()], atol=1e-5)
        np.testing.assert_allclose(camera[2], depth.ravel(), atol=1e-5)

    def test_input_pose_to_opencv_transform(self):
        rotation = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        translation = np.array([.2, -.4, .6]); q = np.diag([1., -1., -1.])
        camera_to_world = np.eye(4); camera_to_world[:3,:3] = rotation; camera_to_world[:3,3] = translation
        e = np.eye(4); e[:3,:3] = q @ rotation.T; e[:3,3] = -q @ rotation.T @ translation
        np.testing.assert_allclose(np.linalg.inv(e), camera_to_world @ np.diag([1., -1., -1., 1.]))

    def test_binary_ply_layout(self):
        xyz = np.array([[1., 2., 3.], [4., 5., 6.]], dtype=np.float32)
        rgb = np.array([[1, 2, 3], [4, 5, 6]], dtype=np.uint8)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'example.ply'
            cloud.write_ply(path, xyz, rgb)
            data = path.read_bytes(); header, body = data.split(b'end_header\n', 1)
            self.assertIn(b'element vertex 2\n', header)
            self.assertEqual(len(body), 30)
            self.assertEqual(body[12:15], bytes([1, 2, 3]))
            with self.assertRaises(FileExistsError):
                cloud.write_ply(path, xyz, rgb)


if __name__ == '__main__':
    unittest.main()
