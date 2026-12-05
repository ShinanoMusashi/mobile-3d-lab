# 扫描两帧几何检查

此工具检查两帧之间的画面特征与相机位姿、相机内参是否大致一致。它读取扫描目录里的 `video.mp4` 和 `frame_metadata.json`，不修改扫描数据，也不生成重建模型。没有逐帧元数据的旧扫描不能使用此工具。位姿可以来自 ARKit 或 ARCore；两者都使用 Y 轴向上的米制世界坐标，以及 X 向右、Y 向上、朝向负 Z 的相机坐标。

## 准备独立环境

需要 `ffmpeg` 和 `ffprobe` 命令在 `PATH` 中（通常随同一个 FFmpeg 安装包提供）。建议用独立的 Python 3.11 或 3.12 虚拟环境安装 NumPy 与 OpenCV，不要将这些实验依赖安装到后端服务使用的 `.venv`：

```bash
python3.12 -m venv /tmp/m3l-geometry-env
/tmp/m3l-geometry-env/bin/python -m pip install numpy opencv-python-headless
ffmpeg -version
ffprobe -version
```

如果 `python3.12` 不在 PATH 中，请替换成机器上可用的 Python 3.11 或 3.12 可执行文件。`opencv-python-headless` 应包含 SIFT 实现。

## 选择帧并运行

从 `m3l-backend` 目录运行，指定某一次扫描的目录，再提供两个视频时间，单位为秒：

```bash
/tmp/m3l-geometry-env/bin/python scripts/check_frame_geometry.py \
  data/scans/扫描ID 20.005 22.007
```

上面的时间仅为示例，换成当前扫描内的时间。程序为每个请求时间选择元数据里最近的一帧，再核对其视频 PTS 并解码原始未旋转图像。选择时尽量使用：

- `trackingState` 为 `normal` 的帧；避开开始时的初始化、快速运动和明显模糊。
- 同时看得到静止、有纹理的区域的两帧；两帧之间有少量平移，但不要隔得太远以至于画面没有重叠。行人、腿、屏幕变化等动态区域会造成错误匹配。
- 多组不同时间的帧。两帧基线非常小会导致结果不稳定；脚本在位移小于 1 厘米时提示，但超过该值也不代表结果可靠。

可以用以下只读命令查看每秒附近记录到的状态和相机位置，帮助挑选时间；把目录改成自己的扫描目录：

```bash
/tmp/m3l-geometry-env/bin/python - data/scans/扫描ID <<'PY'
import json, sys
from pathlib import Path
frames = json.loads((Path(sys.argv[1]) / 'frame_metadata.json').read_text())['frames']
for second in range(int(frames[-1]['videoTime']) + 1):
    frame = min(frames, key=lambda f: abs(f['videoTime'] - second))
    position = [round(frame['cameraToWorld'][i][3], 3) for i in range(3)]
    print(f"{frame['videoTime']:7.3f} s  {frame['trackingState']:12}  position={position} m")
PY
```

## 结果怎么看

输出是 JSON。`metadataSeconds` 是实际选中的时间；`decodedPTSSeconds` 和 `ptsDifferenceSeconds` 用来核对视频帧与元数据的时间。`trackingStates` 为选中帧的追踪状态；`baselineMetersReportedByARKit` 是位姿报告的两帧位移，不是实测距离。Android 扫描也写在这个字段里。

`descriptorMatches` 是 SIFT 特征匹配数；`visualRansacInliers` 是单独由图像估计基础矩阵时保留的匹配数。程序使用相机内参和 ARKit 相对位姿计算这些内点的极线误差：`epipolarErrorPixelsMedian` 和 `epipolarErrorPixelsP90` 以 `analysisImageSize` 所示缩放图像上的像素为单位，不能直接与原分辨率的像素误差比较。`positiveDepthBothCameras` 表示三角化点落在两个相机前方的数量，应与内点数一起看。

内点数量太少、误匹配、物体移动、画面模糊或相机几乎未平移时，结果可能不可靠；中位数较小也不能忽略 P90 较大或其他帧对失败。该检查只能作为方向和几何一致性的初步证据：它**不验证平移绝对尺度、深度准确度、全局轨迹精度、图像与位姿的物理同步，也不证明点云可正确融合**。最终仍需更多视角及具有已知尺寸或参考深度的数据验证。
