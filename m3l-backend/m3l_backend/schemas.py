from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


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


class MotionClip(BaseModel):
    startedAt: datetime
    endedAt: datetime
    coordinateSystem: Literal[
        "arkit-world-y-up-meters",
        "arcore-world-y-up-meters",
    ] = "arkit-world-y-up-meters"
    samples: list[MotionSample] = Field(min_length=1)

    @model_validator(mode="after")
    def ended_after_start(self) -> "MotionClip":
        if self.endedAt < self.startedAt:
            raise ValueError("endedAt is earlier than startedAt")
        return self


class ScanSummary(BaseModel):
    id: str
    createdAt: datetime
    durationSec: float
    sampleCount: int
    videoUrl: str
    motionUrl: str


def clip_duration_sec(clip: MotionClip) -> float:
    span = max(sample.t for sample in clip.samples)
    if span > 0:
        return span
    return max((clip.endedAt - clip.startedAt).total_seconds(), 0.0)
