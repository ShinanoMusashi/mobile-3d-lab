# 多帧轨迹证据研究快照 / Trajectory evidence research snapshot

This is an **offline, scene-specific experiment**, not production reconstruction, object detection, or a validated 3D model. It supplements the existing web application; it does not change its behavior. The raw scan, video, depth arrays, frames, model weights and derived images are not included.

这是离线研究快照，不会改变网页或自动过滤点云。实验用人工框定的瓶盖、瓶肩和标签跟踪点，并用额外视角记录连续几何残差。绿色/低残差不等于正确，反射、遮挡、重复纹理、相机位姿与内参误差都可能误导结果。不存在完整逐帧物体掩码，LK 金字塔支持区域也大于原始 21×21 像素窗口。

## Current pipeline / 当前模型和输入

The production reconstruction experiment uses **one learned depth model**, Depth Anything V2 Metric Small (indoor). It takes decoded RGB video frames; the existing backend script rotates each frame into the expected image orientation for inference and restores predictions to the captured-image orientation. It produces a per-frame estimated depth map. Camera intrinsics, camera-to-world poses and per-frame video times are recorded separately by the phone and used for back-projection. The model's metric scale and optical-axis depth convention are assumptions requiring validation. Image point detection (Shi–Tomasi), LK optical flow, projection and triangulation here are classical algorithms, not additional learned models. SAM 2 and CoTracker were discussed as possibilities but are not used in this experiment. Consult the backend scripts for exact input and model configuration.

现有管线使用一个学习型深度模型；视频帧是模型输入，手机采集的相机内参、逐帧位姿和时间戳用于后续几何，不是该模型输入。这里的角点、LK 光流和三角化是传统算法。SAM 2 和 CoTracker 只是讨论过的可选方案，未用于本实验。

## Findings and limitations / 结果和限制

- 先前对瓶盖 12 个轨迹的红色标记只表示未通过预设 2 px 对极门槛，并非人工真值；旧流程还跳过了对这些点的额外视角检查。补测后 12 个点均可追踪，其中 10 个在两个额外视角重投影误差均小于 2 px。其他视角共享同一视频、纹理、相机位姿和内参，不能证明物理对应正确。
- 原始数据来自单个拍摄，样本相关、区域由人手工指定；额外帧检查不排除旋转对称、反光或追踪窗口混入背景。瓶肩的点更少，不能由亮度单独确定反射。后续应通过额外的、带真实参考的场景验证，并保留轨迹连续误差和未知状态。
- 与背景尺度对照时，瓶盖与标签区域的偏差不同；不能把瓶盖比例直接应用到整瓶。实验没有实现分割、配准、融合或更正网页点云。

## Reproduction / 复现

These scripts preserve the exact original research setup. **They are not general-purpose tools**: they assume the same sensor orientation, 1920×1440 frames, row-major camera matrices, frame indices 678–758 at step 10, held-out frames 668 and 768, and the manually drawn polygons in `run_multitime.py`. Only use them with a compatible dataset and separately verify that metadata indices and video PTS align; no bundled data are provided. The extra-view images may contain private scene content, so keep outputs private.

Inputs (all on your own machine):

- `M3L_SCAN_DIR`: directory containing `frame_metadata.json` and `video.mp4` from a compatible scan; its metadata fields must match the original ARKit schema.
- `M3L_FRAMES_DIR`: directory containing the nine **unrotated** raw RGB frames named `frame_01.png` through `frame_09.png`, corresponding to indices 678, 688, …, 758. Extract with `ffmpeg -noautorotate` and independently verify frame indices and PTS.
- A Python environment with numpy and OpenCV, plus `ffmpeg` on PATH; the project backend `uv` environment provides the Python dependencies.

All output directories must **not exist**. The commands never write to the input scan or frame directory:

```sh
export M3L_SCAN_DIR=/path/to/private/scan
export M3L_FRAMES_DIR=/path/to/private/frames
export M3L_TRACK_OUTPUT_DIR=/path/to/new/tracks
python research/trajectory-evidence/run_multitime.py
export M3L_TRACK_DIR="$M3L_TRACK_OUTPUT_DIR"
export M3L_VIEWS_OUTPUT_DIR=/path/to/new/views
python research/trajectory-evidence/all_heldout.py
export M3L_VIEWS_DIR="$M3L_VIEWS_OUTPUT_DIR"
python research/trajectory-evidence/assess.py --out /path/to/new/assessment
export M3L_ASSESS_REPORT=/path/to/new/assessment/report.json
python research/trajectory-evidence/evidence.py --out /path/to/new/evidence
```

`all_heldout.py` will decode two additional frames into its new output directory. `assess.py` records uncertainty and the original geometry gate; `evidence.py` records continuous residuals for **all surviving tracks**, including old gate failures. Both produce scene-derived images and JSON; do not publish them without reviewing content. The masks only cover manually selected object parts in one frame, not a verified full object mask across the video.

Smoke tests: `python research/trajectory-evidence/assess.py --test` and `python research/trajectory-evidence/evidence.py --test`. These synthetic tests check basic classification and color-scale behavior; they do not validate matching accuracy or generalization.
