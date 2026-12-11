# 自动重建工作脚本

`scripts/reconstruct_scan.py` 使用已有离线 Depth Anything V2 模型，从一段新版 iOS 扫描中选出 3–5 帧，运行深度推理并生成彩色点云 PLY。输出只是原始点云叠加，没有自动配准、尺度校正、降噪、网格或 GLB，不能认为已达到测量精度。

依赖与上传服务共用 `uv sync` 安装的环境，其中包括 PyTorch、Transformers、NumPy、Pillow、safetensors 和 OpenCV，以及命令行 `ffmpeg`、`ffprobe`。模型目录需要官方 Indoor Small 的 `model.safetensors`、`config.json` 和 `preprocessor_config.json`，脚本会验证模型权重的 SHA-256 并离线加载。依赖安装和模型准备见 [深度实验](depth-experiment.md)。

后端默认用当前虚拟环境的 Python 跑重建，模型路径由后端配置提供。在 `m3l-backend` 目录独立执行示例：

```bash
uv run python scripts/reconstruct_scan.py \
  --scan-dir data/scans/扫描ID \
  --output-dir /tmp/新的输出目录 \
  --model-dir ../weights/depth-anything-v2-metric-indoor-small
```

脚本只接受含版本 1 ARKit 帧元数据的扫描。它在最长的连续正常追踪区段中等待至少 1 秒稳定期，然后选择时间间隔至少 0.5 秒、相邻位置平移至少 3 厘米的 3–5 帧；门槛是实验启发式，无法保证画面清晰或存在视觉重叠。追踪或视角变化不足时脚本失败并提示重新扫描。旧扫描或 Android 扫描若没有帧元数据无法使用本流程。

处理在输出目录同一磁盘的临时目录中进行，深度和点云两个阶段都成功后才发布新输出目录；不覆盖已有目录，也不修改输入扫描。输出包括 `combined.ply`、逐帧 PLY、`depth/` 与 `manifest.json`，若可用 OpenCV，还包括 `frame_overlay.png`。深度、视频和点云可能包含私人场景，应保留在本机或用户明确指定的位置。
