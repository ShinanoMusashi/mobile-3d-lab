"""Height proxies must reflect selected geometry, never the reference value."""
import numpy as np
import pytest
from m3l_backend.height_measurement import HeightFrame, measure_height


def make_frame(index=0, depth=None, pose=None, top=(.25, .1, .125, .1), support=(.25, .3, .125, .1)):
    if depth is None:
        depth = np.ones((50, 80), np.float32) * 2
    if pose is None:
        pose = np.eye(4)
    return HeightFrame(index, depth, np.array([[100., 0, 40], [0,100,25], [0,0,1]]), pose, top, support)


def test_world_y_difference_and_frame_spread():
    pose = np.eye(4); pose[1,3] = 4.5
    second = make_frame(1, pose=pose)
    report = measure_height([make_frame(), second])
    # 10-pixel vertical difference * 2m / 100px = 0.2 m.
    assert report['frames'][0]['heightProxyMeters'] == pytest.approx(.2)
    assert report['frames'][1]['heightProxyMeters'] == pytest.approx(.2)
    assert report['frameMedianMeters'] == pytest.approx(.2)
    assert report['frameMinimumMeters'] == pytest.approx(report['frameMaximumMeters'])
    assert report['frames'][0]['top']['validFraction'] == 1
    assert report['frames'][0]['top']['boundsProcessedPixels'] == [20, 5, 10, 5]


def test_signed_result_and_robust_median():
    frame = make_frame(top=(.25,.3,.125,.1), support=(.25,.1,.125,.1))
    assert measure_height([frame])['frames'][0]['heightProxyMeters'] == pytest.approx(-.2)
    assert measure_height([frame])['frames'][0]['warning']
    depth = np.full((50,80),2.,np.float32); depth[5,20] = 10
    assert measure_height([make_frame(depth=depth)])['frameMedianMeters'] == pytest.approx(.2)


def test_rotated_camera_uses_world_y_and_optical_depth():
    pose = np.array([[1.,0,0,0], [0,0,-1,3], [0,1,0,0], [0,0,0,1]])
    depth = np.full((50,80),2.,np.float32)
    depth[15:20,20:30] = 1.8
    result = measure_height([make_frame(depth=depth,pose=pose)])
    assert result['frameMedianMeters'] == pytest.approx(.2)


def test_invalid_depth_and_rectangles_rejected():
    depth = np.full((50,80),np.nan,np.float32)
    with pytest.raises(ValueError,match='有效深度不足'):
        measure_height([make_frame(depth=depth)])
    with pytest.raises(ValueError,match='重叠'):
        measure_height([make_frame(support=(.3,.15,.1,.1))])
    with pytest.raises(ValueError,match='太小'):
        measure_height([make_frame(top=(.2,.2,.001,.001))])
    with pytest.raises(ValueError,match='画面内'):
        measure_height([make_frame(top=(.9,.1,.2,.1))])
    with pytest.raises(ValueError,match='重复'):
        measure_height([make_frame(),make_frame()])


def test_invalid_pose_and_intrinsics_rejected():
    frame = make_frame()
    bad = np.eye(4); bad[0,0] = 2
    with pytest.raises(ValueError,match='刚体'):
        measure_height([make_frame(pose=bad)])
    singular = np.array([[1.,1,0],[1,1,0],[0,0,1]])
    with pytest.raises(ValueError,match='内参'):
        measure_height([HeightFrame(0,frame.depth,singular,frame.camera_to_world,frame.top_rect,frame.support_rect)])
