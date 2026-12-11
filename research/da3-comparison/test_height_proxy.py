import unittest
import numpy as np
from height_proxy import rectangle, sample_y
from compare_resolutions import expected_camera


class HeightProxyTests(unittest.TestCase):
    def setUp(self):
        self.frame = {'cameraToWorld': np.eye(4).tolist(),
                      'intrinsics': [[10., 0., 5.], [0., 10., 5.], [0., 0., 1.]]}
        k, e = expected_camera(self.frame, 10, 10, 10, 10)
        self.run = {'ids':[758], 'depth':np.full((1,10,10),2.), 'K':np.array([k]), 'E':np.array([e])}

    def test_patch_vertical_difference(self):
        cap = sample_y(self.run, 758, self.frame, 10, 10, [2,2,6,4])
        base = sample_y(self.run, 758, self.frame, 10, 10, [2,5,6,7])
        self.assertAlmostEqual(float(np.median(cap)-np.median(base)), .6, places=6)

    def test_invalid_roi_rejected(self):
        with self.assertRaises(ValueError): rectangle([1,1,10,3],10,10)
        with self.assertRaises(ValueError): rectangle([4,1,2,3],10,10)

    def test_camera_mismatch_and_empty_patch_rejected(self):
        self.run['K'][0,0,0] += 5
        with self.assertRaises(ValueError): sample_y(self.run, 758, self.frame, 10, 10, [2,2,6,4])
        self.run['K'][0,0,0] -= 5
        self.run['depth'][:] = np.nan
        with self.assertRaises(ValueError): sample_y(self.run, 758, self.frame, 10, 10, [2,2,6,4])


if __name__ == '__main__': unittest.main()
