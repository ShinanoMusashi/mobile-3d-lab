# m3l-backend

接收手机上传的视频、motion 和可选的逐帧相机数据，在浏览器预览视频和路径，并在后台生成实验点云。

OpenAPI 由 FastAPI 生成：`/openapi.json` 和 `/docs`。

## 运行

`uv sync` 会按 `.python-version` 准备 Python 3.12，并安装上传服务和离线重建依赖。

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

重建和上传服务共用上面的虚拟环境，其中包含 PyTorch 2.15.0（CPU 构建）、Transformers 5.26.0、NumPy 2.5.5、Pillow 13.0.0、safetensors 0.8.0 和 OpenCV。系统还需 `ffmpeg` 和 `ffprobe`。

将官方模型的 `model.safetensors`、`config.json` 和 `preprocessor_config.json` 放到仓库根目录的 `weights/depth-anything-v2-metric-indoor-small/`；获取方式见 [深度实验](depth-experiment.md)。重建在本机离线运行，默认使用当前虚拟环境的 Python，可用 `M3L_RECON_PYTHON` 和 `M3L_RECON_MODEL_DIR` 环境变量覆盖 Python 或模型目录。模型与结果不纳入 Git。

使用上方命令启动单个 Uvicorn 进程（不要使用多个 workers 或多进程 reload），上传带 iOS 逐帧数据的新扫描后会自动排队。浏览器显示状态，完成后可在“实验点云”和“拍摄轨迹”之间切换，并下载完整 PLY；含帧数据的旧扫描可手动生成，缺帧数据的旧扫描和当前 Android 上传不可生成。API 可通过 `GET /api/scans/{id}/reconstruction` 查看状态，通过 `POST` 同一路径生成旧扫描或重试失败任务。任务串行执行；重启时未完成的任务会标记中断，可手动重试。关闭服务会等待当前任务完成。

输出仅是 3–5 帧的实验性点云叠加，**不是经过配准、降噪的房间网格**，也未启用实验尺度校正；结果可能错位。生成失败时原始扫描仍保留。每次处理还保存用于复现的深度图和逐帧 PLY，占用额外磁盘空间。详细约定见 [自动重建工作脚本](automatic-reconstruction.md)。可用 [相邻帧对齐诊断](point-cloud-alignment-diagnostic.md) 检查重叠特征和错位；诊断不会自动更改点云。

## 网页特征轨迹诊断（实验）

在浏览器选择带逐帧相机元数据的视频扫描，找到“特征轨迹诊断（实验）”：

1. 输入从 **0** 开始的起始和结束帧索引，两者间隔须为 2–120 帧；所采样的帧均需为正常相机跟踪。
2. 点击“加载起始帧”，在原始方向画面上拖动框选要检查的静止区域（如瓶盖或标签），也可填写框的像素坐标。坐标以未经旋转的相机图像左上角为原点，可能和上方播放器的显示方向不同。
3. 点击“生成轨迹诊断”，完成后查看候选轨迹、几何摘要和逐点数据，并可下载图像与 JSON。

工具从视频提取对应的未旋转帧，按索引及时间戳核对相机数据；在选区提取角点，用双向光流跟踪，再结合相机位姿计算端点几何残差。若前后有可用的额外帧，也会报告额外视角的投影证据。图中轨迹只是候选，2 像素门槛不代表真实匹配，未通过也不代表错误；遮挡、反光、重复纹理、相机位姿或内参误差均会影响结果。当前缺少经复核的逐帧物体掩码，轨迹状态为“未知”，请结合逐点数据和实际画面判断。

网页版本由用户为**当前扫描**选择帧和区域；此前研究图使用固定帧、为特定瓶子手工标记的区域和另外的离线分析，因此两者不一定产生相同结果。网页诊断不会自动识别物体、移除点、校正深度、配准或融合点云，也无法证明三维模型准确。

功能需要 `ffmpeg`、`ffprobe`、OpenCV，以及与视频对齐的逐帧相机数据；当前原始画面上限为 400 万像素。轨迹诊断与点云重建共享单线程队列，诊断最多一个任务运行或排队，每个扫描最多保留 30 个诊断任务；重启中断的任务需重新创建。服务默认没有登录认证，能访问服务的人也可能访问扫描和诊断结果；公开部署前应自行配置访问控制。

API 可通过 `POST /api/scans/{id}/trajectory-diagnostic` 提交 `startFrame`、`endFrame` 和原始像素 `polygon`；`GET /api/scans/{id}/trajectory-diagnostic/{jobId}` 查询状态，再使用返回的 `artifacts` 链接下载 `tracks.png` 与 `summary.json`。输入坐标须落在原图范围内，后端会复查帧号、时间戳、相机数据和区域；失败不会覆盖原扫描或已有点云。

## 测试

```bash
uv run pytest
```
