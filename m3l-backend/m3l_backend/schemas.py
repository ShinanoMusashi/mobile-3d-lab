from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Vec3(BaseModel):
    x: float
    y: float
    z: float


class Orientation(BaseModel):
    pitch: float
    yaw: float
    roll: float


class MotionSample(BaseModel):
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
    timestamp: FiniteFloat = Field(ge=0)
    videoTime: FiniteFloat = Field(ge=0)
    imageWidth: int = Field(gt=0)
    imageHeight: int = Field(gt=0)
    intrinsics: list[Row3] = Field(min_length=3, max_length=3)
    cameraToWorld: list[Row4] = Field(min_length=4, max_length=4)
    trackingState: str = Field(min_length=1)
    trackingReason: str | None = None


class FrameMetadata(BaseModel):
    """Per-frame camera data in raw image coordinates, matched to encoded video PTS."""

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
    status: Literal["queued", "running", "completed", "failed", "unavailable"]
    message: str
    pointCloudUrl: str | None = None


class ScanSummary(BaseModel):
    id: str
    createdAt: datetime
    durationSec: float
    sampleCount: int
    videoUrl: str
    motionUrl: str
    frameMetadataUrl: str | None = None


def clip_duration_sec(clip: MotionClip) -> float:
    span = max(sample.t for sample in clip.samples)
    if span > 0:
        return span
    return max((clip.endedAt - clip.startedAt).total_seconds(), 0.0)
