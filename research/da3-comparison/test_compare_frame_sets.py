import unittest

import numpy as np
import compare_frame_sets as compare


class FrameColorTests(unittest.TestCase):
    def test_fourth_frame_has_own_color(self):
        union = [678, 718, 758, 837]
        three = compare.assign_frame_colors(union[:3], np.array([0, 1, 2]), union)
        four = compare.assign_frame_colors(union, np.array([0, 1, 2, 3]), union)
        np.testing.assert_array_equal(three, [0, 1, 2])
        np.testing.assert_array_equal(four, [0, 1, 2, 3])
        self.assertEqual(compare.COLOR_NAMES[int(four[3])], 'yellow')
        self.assertEqual(len(np.unique(compare.FRAME_COLORS[:4], axis=0)), 4)

    def test_shared_frame_colors_do_not_depend_on_local_position(self):
        union = [2, 4, 6, 8]
        np.testing.assert_array_equal(compare.assign_frame_colors([2, 6], np.array([0, 1]), union), [0, 2])
        np.testing.assert_array_equal(compare.assign_frame_colors([4, 6, 8], np.array([0, 1, 2]), union), [1, 2, 3])

    def test_invalid_local_indices_rejected(self):
        with self.assertRaises(ValueError):
            compare.assign_frame_colors([2, 4], np.array([2]), [2, 4])
        with self.assertRaises(ValueError):
            compare.assign_frame_colors([2, 4], np.array([-1]), [2, 4])
        with self.assertRaises(ValueError):
            compare.assign_frame_colors([2, 4], np.array([0.5]), [2, 4])


if __name__ == '__main__':
    unittest.main()
