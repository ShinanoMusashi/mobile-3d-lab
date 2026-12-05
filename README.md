# Mobile 3D Lab

用 iPhone 14 Plus 扫描单个房间，在服务器上重建 3D 网格，并通过浏览器查看和下载 GLB。

## 当前方案

1. iPhone 用 Swift 和 ARKit 保存 RGB 关键帧、相机内参和位姿。
2. Mac 先验证预训练室内深度模型、点云对齐和融合；Intel NUC 作为后续硬件对照。
3. FastAPI 接收扫描包并返回任务状态，Three.js 显示结果。

首个目标是扫一个带桌子的墙角，检查点云对齐并与卷尺测量对照。Mac 已完成少量帧的深度推理和点云叠加实验；完整重建耗时与精度、NUC 的配置和性能仍待验证。

- [项目提案](PROJECT_PROPOSAL.md)
- [预训练模型与 NUC 测试计划](PROJECT_PROPOSAL.md#nuc-baseline)
- [初步采集后端](m3l-backend/README.md)：上传视频和 motion，并在浏览器预览视频与路径
- [重建问题与实施计划](RECONSTRUCTION_PLAN.md)：手持抖动、深度对齐、动态物体和实验验收
