# Mobile 3D Lab

用 iPhone 14 Plus 扫描单个房间，在服务器上重建 3D 网格，并通过浏览器查看和下载 GLB。

## 当前方案

1. iPhone 用 Swift 和 ARKit 保存 RGB 关键帧、相机内参和位姿。
2. Intel NUC 先用 CPU 验证预训练的室内深度模型和 Open3D 融合。
3. FastAPI 接收扫描包并返回任务状态，Three.js 显示结果。

首个目标是扫一个带桌子的墙角，检查点云对齐并与卷尺测量对照。NUC 的具体配置和推理耗时待测，4090 可在之后有访问权限时用于加速。

- [项目提案](PROJECT_PROPOSAL.md)
- [预训练模型与 NUC 测试计划](PROJECT_PROPOSAL.md#nuc-baseline)
- [初步采集后端](m3l-backend/README.md)：上传视频和 motion，并在浏览器预览视频与路径
