# Redwood RGB-D 投影基线

此实验将 Open3D 的公开 `SampleRedwoodRGBDImages` 中的参考深度和相机轨迹送入本项目的 `build_point_cloud.project()`，并将生成点投影到另一帧，与另一帧的深度做对比。它帮助检查反投影、相机轴变换和位姿方向；不使用也不上传手机扫描。

## 准备与运行

样本来自 [Open3D SampleRedwoodRGBDImages](https://www.open3d.org/docs/latest/python_api/open3d.data.SampleRedwoodRGBDImages.html)，包含 5 组 640×480 RGB-D 图、相机内参和轨迹。只在临时目录下载，不把样本提交到仓库：

```bash
mkdir -p /tmp/m3l-redwood
curl -fL -o /tmp/m3l-redwood/sample.zip \
  https://github.com/isl-org/open3d_downloads/releases/download/20220301-data/SampleRedwoodRGBDImages.zip
unzip -q /tmp/m3l-redwood/sample.zip -d /tmp/m3l-redwood/data
```

使用含 NumPy、OpenCV 的独立 Python 环境；可复用 [几何检查](geometry-check.md) 中创建的 `/tmp/m3l-geometry-env`。在 `m3l-backend` 目录执行：

```bash
/tmp/m3l-geometry-env/bin/python scripts/check_redwood_projection.py /tmp/m3l-redwood/data
```

结果为标准输出中的 JSON，不写入或修改输入数据。可将输出重定向到自己的实验目录进行记录。

## 约定与结果

- `camera_primesense.json` 的内参矩阵按列存储；参考深度 PNG 是毫米，除以 1000 转成米。深度以相机光轴 Z 为方向。
- `trajectory.log` 的 4×4 位姿按 Open3D 示例用作 camera-to-world；目标帧投影使用其逆矩阵。Redwood 图像使用计算机视觉相机轴（X 右、Y 下、Z 前）；调用项目 AR 轴反投影时，将 camera-to-world 右乘 `diag(1,-1,-1,1)`。本实验没有使用 Open3D TSDF，也没有修改相机位姿或进行配准。
- 每隔 2 像素采样源帧的 0.05～3 米有效深度，将点投到目标画面后，对落在图内且两帧均有有效深度的点，按最近像素比较目标 Z 值。输出有效点数、绝对 Z 残差中位数、P90 和小于 5 cm 的比例；遮挡没有专门处理，超出画面与无效深度不进入统计。
- 一次本机运行：0→1 帧（基线约 2.33 cm）有效 65,646 点，中位残差约 0.52 cm、P90 约 1.50 cm；0→4 帧（基线约 9.79 cm）有效 62,920 点，中位约 0.54 cm、P90 约 1.65 cm。故意不转换相机轴或将源位姿错误取逆时，这两组没有有效共同视域；这两个控制项不代表所有错误都会被检查识别。

这些结果支持反投影和坐标转换在此公开样本上的基本一致性，但参考深度与轨迹本身也存在误差；重叠条件和最近像素采样会影响统计。结果不验证 iPhone 的物理时间同步、手机视频旋转、RGB 颜色配准、模型深度的真实尺度或整个场景精度，也不能与不同场景下的特征点三维距离直接比较。
