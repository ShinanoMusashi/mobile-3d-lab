import numpy as np
import pytest

from m3l_backend.object_cloud import ObjectFrame, build_object_cloud


def frame(z=2., *, x=1, mask=True, camera_x=0.):
    depth = np.full((3, 3), z, dtype=np.float32)
    rgb = np.zeros((3, 3, 3), dtype=np.uint8)
    rgb[1, x] = [12, 34, 56]
    selected = np.zeros((3, 3), dtype=bool)
    selected[1, x] = mask
    pose = np.eye(4)
    pose[0, 3] = camera_x
    return ObjectFrame(rgb, depth, np.array([[2., 0., 1.], [0., 2., 1.], [0., 0., 1.]]), pose, selected)


def source_point(cloud, frame_number, pixel):
    matches = (cloud.source_frame == frame_number) & np.all(cloud.source_pixel == pixel, axis=1)
    assert matches.sum() == 1
    return np.flatnonzero(matches)[0]


def test_reprojection_world_coordinates_colors_and_source_pixels():
    cloud = build_object_cloud([frame(), frame(x=0, camera_x=1.)])
    i = source_point(cloud, 0, [1, 1])
    j = source_point(cloud, 1, [0, 1])
    np.testing.assert_allclose(cloud.points[[i, j]], [[0, 0, -2], [0, 0, -2]])
    np.testing.assert_array_equal(cloud.colors[i], [12, 34, 56])
    assert cloud.support_views[i] == cloud.support_views[j] == 1
    assert cloud.unknown_views[i] == 0
    assert cloud.categories()['supported'][i]


def test_front_conflict_behind_occluded_and_invisible_unknown():
    # First source point at z=2.  A farther observation implies free-space
    # conflict, a nearer observation means potential occlusion. Outside mask
    # is unknown; none of these labels is asserted as ground-truth geometry.
    cloud = build_object_cloud([frame(2.), frame(3.), frame(1.), frame(2., mask=False)])
    i = source_point(cloud, 0, [1, 1])
    assert cloud.conflict_views[i] == 1
    assert cloud.support_views[i] == 0
    assert cloud.occluded_views[i] == 1
    assert cloud.unknown_views[i] == 2
    assert cloud.categories()['conflict'][i]


def test_mixed_and_invalid_depth_is_unknown():
    invalid = frame()
    invalid.depth[1, 1] = np.nan
    cloud = build_object_cloud([frame(), frame(), frame(3.), invalid])
    i = source_point(cloud, 0, [1, 1])
    assert cloud.support_views[i] == 1
    assert cloud.conflict_views[i] == 1
    assert cloud.unknown_views[i] == 1
    assert cloud.categories()['mixed'][i]
    assert sum(classification[i] for classification in cloud.categories().values()) == 1
    assert (cloud.support_views + cloud.conflict_views + cloud.unknown_views == 3).all()


def test_wrong_mask_and_empty_valid_data_fail_closed():
    a = frame()
    bad = ObjectFrame(a.rgb, a.depth, a.intrinsics, a.camera_to_world, a.mask.astype(np.uint8))
    with pytest.raises(ValueError, match='mask'):
        build_object_cloud([a, bad])
    with pytest.raises(ValueError, match='no valid masked'):
        build_object_cloud([frame(mask=False), frame(mask=False)])
