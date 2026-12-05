# 扫描帧深度估计实验

此实验在本地运行 Depth Anything V2 Metric Indoor Small，对选中的视频帧估计光轴方向的米制深度。结果用于检查多视角点云对齐，不代表测量真值；室内模型的名义深度范围为 0–20 米。模型以 Hypersim 训练，真实场景中可能有尺度偏差，逐帧深度也可能不一致。

需要 Python 3.12、FFmpeg（包括 `ffmpeg` 和 `ffprobe`）和独立虚拟环境；无需更改后端运行环境。此次 Mac CPU 实验使用 torch 2.15.0、transformers 5.26.0、numpy 2.5.5、Pillow 13.0.0 和 safetensors 0.8.0：

```bash
python3.12 -m venv /tmp/m3l-depth-env
/tmp/m3l-depth-env/bin/python -m pip install 'torch==2.15.0' 'transformers==5.26.0' 'numpy==2.5.5' 'Pillow==13.0.0' 'safetensors==0.8.0'
```

从 [模型官方页面](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf/tree/main) 下载 `model.safetensors`、`config.json` 和 `preprocessor_config.json` 到同一目录。模型文件的官方 SHA-256 是 `e990eb82fbf11b05b7813261196a2b841bdcf5a05f64396724a8987fa90504a3`；脚本每次运行时会核验它。不要把模型权重和用户视频提交到 Git。

运行示例（将路径和时间替换为自己的扫描）：

```bash
HF_HUB_OFFLINE=1 /tmp/m3l-depth-env/bin/python scripts/estimate_depth.py \
  data/scans/扫描ID /path/to/model-dir /path/to/output-dir \
  29.991667 30.991667 31.993333
```

输出目录必须是尚不存在的新路径，脚本不会覆盖已有目录。每个请求时间距最近记录帧不能超过 50 毫秒，多个请求不能选中同一帧。脚本严格本地读取模型（`local_files_only`）；使用 `ffprobe` 找到对应视频 PTS 并验证尺寸，再按编号使用 FFmpeg 的 `-noautorotate` 解码原始像素。图像先根据 MP4 视频轨道的四分之一周旋转变换转正，模型估计后将深度逆旋回原始视频传感器方向，以便与每帧内参匹配。只支持无镜像的 0°、90°、180°、270° 变换，以及 `arkit-world-y-up-meters` 或 `arcore-world-y-up-meters`；暂不处理一般仿射、无逐帧元数据的扫描或追踪状态非 normal 的帧。

每个输出 `depth_<视频时间>.npy` 为原始图像高 × 宽的 float32 数组，值是光轴深度（米）；屏幕显示颜色图无法代替这个数值数组。脚本还打印对应 PTS、图像形状、范围和推理耗时。耗时只计模型前向和输出缩放，不包含模型加载、解码、预处理或写文件，也不代表 Intel NUC 的性能。

官方训练处理代码将 Hypersim 的射线距离换算为光轴深度后训练（[数据集代码](https://github.com/DepthAnything/Depth-Anything-V2/blob/main/metric_depth/dataset/hypersim.py)）；每帧结果在真实数据上依然需要用参考深度或已知尺寸验证。严禁把用户采集的图像上传到模型服务以替代本地推理。
