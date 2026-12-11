"""把一次扫描的视频、运动数据和元数据写到本地目录。"""
import uuid
from datetime import datetime, timezone
from pathlib import Path

from m3l_backend.schemas import MotionClip, ScanSummary, clip_duration_sec


class ScanStore:
    """每个扫描独占一个 UUID 子目录。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def create(self, video: bytes, clip: MotionClip, frame_metadata: bytes | None = None) -> ScanSummary:
        """写入视频、运动 JSON，以及可选的逐帧相机元数据。"""
        scan_id = str(uuid.uuid4())
        folder = self.root / scan_id
        folder.mkdir()
        summary = ScanSummary(
            id=scan_id,
            createdAt=datetime.now(timezone.utc),
            durationSec=clip_duration_sec(clip),
            sampleCount=len(clip.samples),
            videoUrl=f"/api/scans/{scan_id}/video",
            motionUrl=f"/api/scans/{scan_id}/motion",
            frameMetadataUrl=(
                f"/api/scans/{scan_id}/frame-metadata" if frame_metadata is not None else None
            ),
        )
        (folder / "video.mp4").write_bytes(video)
        (folder / "motion.json").write_text(clip.model_dump_json(), encoding="utf-8")
        if frame_metadata is not None:
            (folder / "frame_metadata.json").write_bytes(frame_metadata)
        (folder / "meta.json").write_text(summary.model_dump_json(), encoding="utf-8")
        return summary

    def list_scans(self) -> list[ScanSummary]:
        summaries = []
        for meta_path in self.root.glob("*/meta.json"):
            summaries.append(ScanSummary.model_validate_json(meta_path.read_text(encoding="utf-8")))
        summaries.sort(key=lambda scan: scan.createdAt, reverse=True)
        return summaries

    def get(self, scan_id: str) -> ScanSummary | None:
        meta_path = self._folder(scan_id) / "meta.json"
        if not meta_path.is_file():
            return None
        return ScanSummary.model_validate_json(meta_path.read_text(encoding="utf-8"))

    def video_path(self, scan_id: str) -> Path | None:
        path = self._folder(scan_id) / "video.mp4"
        return path if path.is_file() else None

    def motion_path(self, scan_id: str) -> Path | None:
        path = self._folder(scan_id) / "motion.json"
        return path if path.is_file() else None

    def frame_metadata_path(self, scan_id: str) -> Path | None:
        path = self._folder(scan_id) / "frame_metadata.json"
        return path if path.is_file() else None

    def scan_dir(self, scan_id: str) -> Path:
        return self._folder(scan_id)

    def _folder(self, scan_id: str) -> Path:
        # 只接受合法 UUID，避免用扫描 ID 做路径穿越。
        try:
            parsed = uuid.UUID(scan_id)
        except ValueError:
            return self.root / "invalid"
        return self.root / str(parsed)
