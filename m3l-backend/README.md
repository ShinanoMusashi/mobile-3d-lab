# m3l-backend

接收手机上传的视频、motion 和可选的逐帧相机数据，在浏览器预览视频和路径，并在后台生成实验点云。

OpenAPI 由 FastAPI 生成：`/openapi.json` 和 `/docs`。

## 运行

`uv sync` 会按 `.python-version` 准备 Python 3.11。

```bash
cd m3l-backend
uv sync
uv run uvicorn m3l_backend.main:app --host 0.0.0.0 --port 8000
```

浏览器打开 http://127.0.0.1:8000 。

手机和电脑在同一局域网时，App 使用电脑的局域网地址：

```bash
flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000
```

把地址换成这台电脑的实际 IP。扫描文件写在 `m3l-backend/data/scans/`，不进入 Git。

## 自动生成实验点云

为避免影响接收上传的后端环境，先准备独立重建环境（需要 Python 3.12、`ffmpeg` 和 `ffprobe`）：

```bash
python3.12 -m venv .venv-reconstruction
.venv-reconstruction/bin/python -m pip install 'torch==2.15.0' 'transformers==5.26.0' 'numpy==2.5.5' 'Pillow==13.0.0' 'safetensors==0.8.0' opencv-python-headless
```

将官方模型的 `model.safetensors`、`config.json` 和 `preprocessor_config.json` 放到仓库根目录的 `weights/depth-anything-v2-metric-indoor-small/`；获取方式见 [深度实验](depth-experiment.md)。重建在本机离线运行，可用 `M3L_RECON_PYTHON` 和 `M3L_RECON_MODEL_DIR` 环境变量覆盖 Python 或模型目录。环境、模型与结果不纳入 Git。

使用上方命令启动单个 Uvicorn 进程（不要使用多个 workers 或多进程 reload），上传带 iOS 逐帧数据的新扫描后会自动排队。浏览器显示状态，完成后可在“实验点云”和“拍摄轨迹”之间切换，并下载完整 PLY；含帧数据的旧扫描可手动生成，缺帧数据的旧扫描和当前 Android 上传不可生成。API 可通过 `GET /api/scans/{id}/reconstruction` 查看状态，通过 `POST` 同一路径生成旧扫描或重试失败任务。任务串行执行；重启时未完成的任务会标记中断，可手动重试。关闭服务会等待当前任务完成。

输出仅是 3–5 帧的实验性点云叠加，**不是经过配准、降噪的房间网格**，也未启用实验尺度校正；结果可能错位。生成失败时原始扫描仍保留。每次处理还保存用于复现的深度图和逐帧 PLY，占用额外磁盘空间。详细约定见 [自动重建工作脚本](automatic-reconstruction.md)。可用 [相邻帧对齐诊断](point-cloud-alignment-diagnostic.md) 检查重叠特征和错位；诊断不会自动更改点云。

## 测试

```bash
uv run pytest
```
