# 手机室内 3D 重建项目提案

## 1. 项目目标与可行性

我们想做一个手机扫描工具。用户拿手机绕房间走一圈，手机记录摄像头画面和拍摄时的相机位置、朝向。扫描结束后，数据上传到服务器，服务器生成房间的 3D 模型。用户可以在浏览器里旋转、缩放查看，也可以下载 `.glb` 文件。

**三人团队用半年做出一个可演示的单房间原型是可行的。** 首版以一个普通卧室或教室为目标，优先还原墙面、地面和大型家具的形状与相对位置。最值得验证的是同一面墙能否从多个角度对齐、房间尺寸是否接近实测，以及扫描失败时能否找到原因。首版采用扫描结束后上传、服务器后台处理的方式。

## 2. 技术架构

```mermaid
flowchart LR
    A[手机摄像头与运动传感器] --> B[ARKit 输出相机位姿]
    B --> C[保存 RGB、内参和位姿]
    C --> D[上传扫描包]
    D --> E[Intel NUC 用 CPU 估计室内深度]
    E --> F[多帧对齐与网格重建]
    F --> G[导出 GLB 并在网页查看]
```

| 环节 | 拟用技术 | 负责的工作 |
|---|---|---|
| 手机采集 | iPhone 14 Plus、Swift、ARKit、Xcode | 由有 Mac 的同学在真机上采集 RGB、位姿和内参 |
| 上传与任务管理 | Python、FastAPI、独立后台进程 | 接收扫描包、保存任务状态、提供模型下载 |
| 深度估计 | Intel NUC、PyTorch CPU、Depth Anything V2 Metric Indoor Small | 从 RGB 关键帧估计米制深度 |
| 几何重建 | Python、NumPy、Open3D | 把多帧数据转换到房间坐标系，融合并提取三角网格 |
| 网页预览 | Three.js、glTF/GLB | 展示可旋转、缩放的模型，提供下载 |

### 手机模块如何记录位置

手机的运动传感器可以测量加速度和旋转。直接对加速度做积分来算位置，会让误差随时间累计。我们计划使用 ARKit 的**视觉惯性追踪**，让系统结合画面里的视觉特征和运动传感器数据，输出每帧的**位姿**，也就是相机在扫描坐标系里的位置和朝向。手机移得太快、房间太暗，或长时间对着一面缺少纹理的白墙时，追踪质量可能下降。采集界面可以据此提示用户减速或重新扫过该区域。 [ARKit 世界追踪](https://developer.apple.com/documentation/arkit/understanding-world-tracking)

手机定期保存有视角变化的关键帧。每帧包含 RGB 图像、时间戳、图像尺寸、相机内参、相机到房间坐标系的变换和追踪状态。首版用 JPEG 和 JSON 打成 ZIP。约定矩阵方向、坐标轴和单位，图像缩放或旋转时同步更新像素与内参的映射。 [ARKit 相机参数](https://developer.apple.com/documentation/arkit/arcamera)

### 视觉与重建模块如何生成房间

团队使用的 iPhone 14 Plus 没有后置 LiDAR，房间深度由服务器从 RGB 帧推断。相机位姿由 ARKit 提供。先用 CPU 跑预训练的室内米制深度模型，再用卷尺和重复视角验证深度尺度与跨帧一致性。 [iPhone 14 Plus 技术规格](https://support.apple.com/en-us/111854) · [ARKit Scene Depth](https://developer.apple.com/documentation/arkit/arconfiguration/framesemantics-swift.struct.scenedepth)

有了深度后，服务器用相机内参把像素转换成相机坐标系中的 3D 点，再用该帧的位姿把点放到房间坐标系。比如从两个角度拍到同一个桌角，两组点转换后应该落在相近的位置。开发时可以**先叠加点云检查对齐，再用 Open3D 的 TSDF 方法融合成网格**。这样出现两层墙时，可以先检查位姿方向、坐标轴和图像配对，再去排查深度模型。 [Open3D RGB-D 融合](https://www.open3d.org/docs/latest/tutorial/pipelines/rgbd_integration.html)

几何稳定后，可以加入**语义识别**，为墙面、门、窗和家具加标签。这样用户能在网页中选中一件家具或查看某类结构。语义识别的第一版可以从少量类别做起，房间模型本身仍由深度和位姿生成。

## 3. 三人分工与半年计划

| 负责人 | 主要交付 |
|---|---|
| 手机端 | 原生扫描界面、关键帧和位姿采集、追踪反馈、扫描包上传 |
| 重建与后端 | 上传 API、任务状态、点云对齐、网格融合、GLB 导出 |
| AI 与展示 | CPU 深度基线、样本深度对比、浏览器预览、测量评估 |

- **第 1 个月，扫一个有桌子的墙角。** 用一台 iPhone 14 Plus 从两个位置采集同一个区域。验证墙和桌沿在点云中能否对齐，并用卷尺测一段已知距离。
- **第 2–3 个月，跑通单间重建。** 实现从手机上传到网页打开 GLB 的完整流程，用同一房间的多次扫描找出最容易失败的环节。
- **第 4–5 个月，验证 AI 深度。** 用 Redwood 的参考深度对比服务器模型，并用实测尺寸验证手机扫描，记录尺寸误差、墙面重影、缺失区域和处理时间。基础几何稳定后，再加少量物体标签。
- **第 6 个月，完成演示。** 在不同房间重复测试，改善常见的追踪丢失和扫描缺口。最终演示包含一次现场扫描、一份可下载的模型，以及模型尺寸与实测尺寸的对照。

## 4. 第一次团队讨论需要确定的事项

1. **确认 NUC 环境。** 记录系统、CPU 型号、内存和可用磁盘，确认一台 Mac 能用 Xcode 在 iPhone 上运行采集 App。
2. **选首个测试场景。** 找一个有桌子、光线稳定、方便实际测量的墙角，让三个人用同一份录制并行开发。
3. **确认比赛允许的准备范围。** 如果赛事要求现场开发，提前练习采集和重建工具，并按具体规则决定哪些代码能带进比赛。 [MLH 标准规则](https://github.com/MLH/mlh-policies/blob/main/standard-hackathon-rules.md)

团队仓库已建好，扫描数据格式、任务分工和实验结果可以先集中记录在这里。 [mobile-3d-lab](https://github.com/ShinanoMusashi/mobile-3d-lab)

<a id="nuc-baseline"></a>

## 5. 预训练模型与 NUC 测试计划

当前可用资源是三台 iPhone 14 Plus、团队的 Mac 和 Windows 电脑，以及计划用于测试的 Intel NUC。4090 主机目前无法访问，且平时在运行其他 AI 模型。首轮用 NUC 做单任务离线测试。NUC 的具体 CPU、内存、系统和模型耗时尚未实测。

| 资源 | 用法 |
|---|---|
| **Depth Anything V2 Metric Indoor Small** | 首选。用 Hypersim 室内数据微调，约 2480 万参数，输出米制深度估计。用 PyTorch CPU 从单张图开始。 [官方实现](https://github.com/DepthAnything/Depth-Anything-V2/tree/main/metric_depth) · [Transformers 权重](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) |
| **ZoeDepth NYU 室内权重** | 可选的第二个预训练模型。用同一批 RGB 帧、相同位姿和融合参数对比结果。 [官方项目与权重](https://github.com/isl-org/ZoeDepth) |
| **OpenVINO Depth Anything V2 示例** | CPU 实测过慢时参考模型转换与推理流程。官方示例使用相对深度权重，转换后应重新核对项目所用米制权重的单位和数值。 [OpenVINO 示例](https://docs.openvino.ai/2024/notebooks/depth-anything-v2-with-output.html) |
| **Open3D Redwood living-room1 样本** | 自带 5 对 RGB 和深度图、相机内参及轨迹，可在手机采集 App 完成前独立验证融合。 [样本说明](https://www.open3d.org/docs/0.19.0/python_api/open3d.data.SampleRedwoodRGBDImages.html) |

1. **记录环境。** 先用 Python 3.11 虚拟环境，装 PyTorch CPU 和 Open3D。记录 NUC 型号、内存、系统及依赖版本。 [PyTorch 安装](https://pytorch.org/get-started/locally/) · [Open3D 安装](https://www.open3d.org/docs/release/getting_started.html)
2. **验证重建。** 用 Redwood 的参考深度和轨迹生成点云，再用 Open3D TSDF 提取网格。检查米与毫米换算、相机变换方向和颜色对齐。 [Open3D 融合教程](https://www.open3d.org/docs/latest/tutorial/pipelines/rgbd_integration.html)
3. **验证模型。** 先用一张 Redwood 的 RGB 图运行室内 Small 权重，再跑完五帧。深度保存为米制 float32 数组，另存预览图。用相同内参、位姿和融合设置替换参考深度，记录分辨率、预热后的单帧耗时、峰值内存和墙面重影。
4. **验证真机。** 用 iPhone 从不同角度录制同一个桌角和墙面。先看点云中同一平面能否对齐，再生成网格并用卷尺核对一段距离。按实测耗时和缺口调整关键帧数量，再试完整房间。

把原始照片、模型权重和生成结果放在各自的本地目录，Git 记录配置和实验结论。
