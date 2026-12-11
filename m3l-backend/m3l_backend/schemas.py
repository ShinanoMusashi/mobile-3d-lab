"""扫描上传与重建接口使用的数据结构。"""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Vec3(BaseModel):
    """三维向量。位置为米，角速度和加速度的单位由采集端约定。"""
    x: float
    y: float
    z: float


class Orientation(BaseModel):
    """相机姿态的 YXZ 欧拉角，单位为弧度。"""
    pitch: float
    yaw: float
    roll: float


class MotionSample(BaseModel):
    """某一时刻的运动样本；传感器缺测时对应字段可为空。"""
    t: float = Field(ge=0)
    position: Vec3 | None = None
    orientation: Orientation | None = None
    rotationRate: Vec3 | None = None
    acceleration: Vec3 | None = None
    linearAcceleration: Vec3 | None = None
    tracking: str | None = None


WorldCoordinateSystem = Literal[
    "arkit-world-y-up-meters",
    "arcore-world-y-up-meters",
]


class MotionClip(BaseModel):
    """一次扫描期间连续采集的运动片段。"""
    startedAt: datetime
    endedAt: datetime
    coordinateSystem: WorldCoordinateSystem = "arkit-world-y-up-meters"
    samples: list[MotionSample] = Field(min_length=1)

    @model_validator(mode="after")
    def ended_after_start(self) -> "MotionClip":
        if self.endedAt < self.startedAt:
            raise ValueError("endedAt is earlier than startedAt")
        return self


FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
Row3 = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
Row4 = Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)]


class RecordedFrame(BaseModel):
    """单帧原始图像坐标下的相机内参、位姿和追踪状态。"""
    timestamp: FiniteFloat = Field(ge=0)
    videoTime: FiniteFloat = Field(ge=0)
    imageWidth: int = Field(gt=0)
    imageHeight: int = Field(gt=0)
    intrinsics: list[Row3] = Field(min_length=3, max_length=3)
    cameraToWorld: list[Row4] = Field(min_length=4, max_length=4)
    trackingState: str = Field(min_length=1)
    trackingReason: str | None = None


class FrameMetadata(BaseModel):
    """逐帧相机数据，使用原始图像坐标，并与编码视频的 PTS 对齐。"""

    model_config = ConfigDict(extra="forbid")

    schemaVersion: Literal[1]
    coordinateSystem: WorldCoordinateSystem
    imageCoordinates: Literal["captured-image-pixels"]
    matrixLayout: Literal["row-major"]
    videoTrackTransform: list[FiniteFloat] = Field(min_length=6, max_length=6)
    frames: list[RecordedFrame] = Field(min_length=1)

    @model_validator(mode="after")
    def frames_in_order(self) -> "FrameMetadata":
        for previous, current in zip(self.frames, self.frames[1:]):
            if current.timestamp <= previous.timestamp or current.videoTime <= previous.videoTime:
                raise ValueError("frame timestamps and video times must be strictly increasing")
        return self


class ReconstructionStatus(BaseModel):
    """一次点云重建任务的状态。完成后才带有点云下载地址。"""
    status: Literal["queued", "running", "completed", "failed", "unavailable"]
    message: str
    pointCloudUrl: str | None = None


class ScanSummary(BaseModel):
    """扫描列表和详情接口返回的摘要。"""
    id: str
    createdAt: datetime
    durationSec: float
    sampleCount: int
    videoUrl: str
    motionUrl: str
    frameMetadataUrl: str | None = None


def clip_duration_sec(clip: MotionClip) -> float:
    """优先用样本时间跨度；样本时间全为 0 时退回起止时刻之差。"""
    span = max(sample.t for sample in clip.samples)
    if span > 0:
        return span
    return max((clip.endedAt - clip.startedAt).total_seconds(), 0.0)
