# iOS 视频帧元数据格式（版本 1）

每次 iOS 扫描包含 MP4、现有 motion JSON，以及可选的帧元数据 JSON。旧扫描或其他平台可以没有帧元数据。每一条 `frames` 记录对应一个**成功写入 MP4 的 ARKit 帧**；采集过程中可能丢帧，不能假设固定帧率。帧元数据不包含深度或图像本身，也不代表已经完成三维重建。

## 顶层字段

| 字段 | 含义 |
|---|---|
| `schemaVersion` | 格式版本，当前为整数 `1`。 |
| `coordinateSystem` | `arkit-world-y-up-meters`：ARKit 右手世界坐标系，位置以米为单位；世界原点及水平轴由 AR session 决定。 |
| `imageCoordinates` | `captured-image-pixels`：内参对应 ARKit 原始、未旋转的 `capturedImage` 像素坐标。 |
| `matrixLayout` | `row-major`：矩阵以二维数组的行排列；使用列向量进行矩阵乘法。 |
| `videoTrackTransform` | MP4 视频轨道的 `CGAffineTransform`，依次为 `[a,b,c,d,tx,ty]`，表示 `x' = a*x + c*y + tx`，`y' = b*x + d*y + ty`。旋转/缩放系数无单位，平移为视频轨道坐标单位。该变换用于显示视频，不能直接套到原始内参上。 |
| `frames` | 按写入顺序排列的帧记录数组，时间严格递增。 |

## 每帧字段

| 字段 | 含义 |
|---|---|
| `timestamp` | `ARFrame.timestamp`，单位秒；使用 ARKit 的时间基准，并非 Unix 时间。 |
| `videoTime` | 该帧实际写入 MP4 的 presentation timestamp，单位秒；以视频轨道时间轴为基准，精度由写入器的 1/600 秒时间刻度决定。应使用视频解码器返回的 PTS 做对应。 |
| `imageWidth`, `imageHeight` | 原始未旋转图像的宽和高，单位像素。 |
| `intrinsics` | 原始图像对应的 3×3 相机内参矩阵 `[[fx,0,cx],[0,fy,cy],[0,0,1]]`；焦距及主点均以像素计，原点在左上角像素的中心。 |
| `cameraToWorld` | 4×4 齐次变换矩阵，把 ARKit 相机坐标的列向量转换到本次会话的世界坐标；旋转部分无单位，最后一列的平移单位为米。 |
| `trackingState` | `normal`、`limited`、`notAvailable` 或 `unknown`。 |
| `trackingReason` | 仅有限制原因时存在，可能为 `initializing`、`excessiveMotion`、`insufficientFeatures`、`relocalizing` 或 `unknown`。 |

ARKit 相机坐标系固定于设备方向：设备处于 landscape-left 时，X 向右、Y 向上，Z 从屏幕朝外；后置相机拍摄方向沿负 Z。不要将此矩阵当成 world-to-camera；需要反方向变换时应求逆。图像坐标和常用计算机视觉相机坐标通常 Y 向下、Z 向前，转换到 ARKit 相机坐标时应显式处理轴向差异。

## 使用注意

1. 使用原始未旋转视频像素及对应 `intrinsics`；解码器可能自动应用视频轨道旋转。若解码后的图像被旋转或缩放，要显式撤销变换，或对像素坐标和内参进行一致的转换，并验证输出图像尺寸。不能直接把竖屏显示图和原始内参配对。
2. 按 `videoTime` 和实际解码帧的 PTS 匹配，而不是假定每秒固定帧数或按 motion 的序号匹配。`timestamp` 和 Dart motion 数据采用不同的时间基准，不能直接相减；实际帧间可能因编码或性能发生间隔。
3. 后续重建先检查或过滤 `limited` / `notAvailable` 追踪帧。将深度按对应的原始像素与内参反投影，并确认深度单位、坐标轴和相机到世界变换方向；在有已知几何的样本上核对后再融合。单目模型输出的米制尺度和跨帧一致性仍需验证。
4. 视频和元数据来自同一个采集过程，但它们还需要真机验证：确认 PTS 对应、视频旋转及帧投影方向正确。压缩视频、曝光变化和追踪误差都可能影响后续重建。

参考：[ARCamera.transform](https://developer.apple.com/documentation/arkit/arcamera/transform)、[ARCamera.intrinsics](https://developer.apple.com/documentation/arkit/arcamera/intrinsics)、[ARCamera.imageResolution](https://developer.apple.com/documentation/arkit/arcamera/imageresolution)。
