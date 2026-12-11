"""几何检查使用合成数据，只需要 NumPy、Pillow 和 pytest。"""
import importlib.util
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")


def load_script(name):
    script = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("transform", "expected"),
    [
        ([1, 0, 0, 1, 0, 0], [[0, 1, 2], [3, 4, 5]]),
        ([0, 1, -1, 0, 0, 0], [[3, 0], [4, 1], [5, 2]]),
        ([-1, 0, 0, -1, 0, 0], [[5, 4, 3], [2, 1, 0]]),
        ([0, -1, 1, 0, 0, 0], [[2, 5], [1, 4], [0, 3]]),
    ],
)
def test_video_orientation_preserves_original_depth_pixels(transform, expected):
    depth_script = load_script("estimate_depth")
    raw = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.uint8)
    rotate, inverse_turns = depth_script.video_orientation(transform)
    image = Image.fromarray(raw)
    displayed = np.asarray(image.transpose(rotate) if rotate is not None else image)
    assert np.array_equal(displayed, np.asarray(expected))
    assert np.array_equal(np.rot90(displayed, inverse_turns), raw)


@pytest.mark.parametrize("transform", [
    [1, 0, 0, -1, 0, 0],  # 镜像
    [1, 0.1, 0, 1, 0, 0],  # 剪切
    [float("nan"), 0, 0, 1, 0, 0],
    [1, 0, 0],
])
def test_video_orientation_rejects_unsupported_transforms(transform):
    with pytest.raises(ValueError):
        load_script("estimate_depth").video_orientation(transform)


def test_backprojection_rotates_translates_and_preserves_rgb():
    cloud = load_script("build_point_cloud")
    intrinsics = np.array([[100., 0., 2.], [0., 80., 1.], [0., 0., 1.]])
    # 相机到世界：绕 Y 轴 +90 度，再平移 [1, 2, 3]。
    camera_to_world = np.array([[0., 0., 1., 1.], [0., 1., 0., 2.],
                                [-1., 0., 0., 3.], [0., 0., 0., 1.]])
    rgb = np.arange(4 * 5 * 3, dtype=np.uint8).reshape(4, 5, 3)
    depth = np.full((4, 5), 2., dtype=np.float32)
    points, colors, _ = cloud.project(rgb, depth, intrinsics, camera_to_world, 1, 0.05, 20.)
    # 原始像素 (u=3, v=2) 得到计算机视觉坐标 [0.02, 0.025, 2]，
    # AR 坐标 [0.02, -0.025, -2]，再乘位姿得到世界坐标 [-1, 1.975, 2.98]。
    index = 2 * 5 + 3
    assert np.allclose(points[index], [-1., 1.975, 2.98], atol=1e-6)
    assert np.array_equal(colors[index], rgb[2, 3])


def test_two_views_of_known_point_agree():
    cloud = load_script("build_point_cloud")
    intrinsics = np.array([[100., 0., 2.], [0., 100., 1.], [0., 0., 1.]])
    depth = np.full((3, 5), 2., dtype=np.float32)
    rgb = np.zeros((3, 5, 3), dtype=np.uint8)
    first_pose = np.eye(4)
    second_pose = np.eye(4)
    second_pose[0, 3] = 0.02
    first, _, _ = cloud.project(rgb, depth, intrinsics, first_pose, 1, 0.05, 20.)
    second, _, _ = cloud.project(rgb, depth, intrinsics, second_pose, 1, 0.05, 20.)
    # 深度 2 米时，平移 2 厘米恰好让特征移动一个像素。
    assert np.allclose(first[1 * 5 + 2], [0., 0., -2.], atol=1e-6)
    assert np.allclose(second[1 * 5 + 1], [0., 0., -2.], atol=1e-6)
