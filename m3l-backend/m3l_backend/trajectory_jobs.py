"""Background, non-destructive trajectory diagnostics for a manually drawn ROI."""
import json
import logging
import math
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable
from pydantic import BaseModel, ConfigDict, Field, model_validator
from m3l_backend.schemas import FrameMetadata
from m3l_backend.store import ScanStore

logger = logging.getLogger(__name__)
ARTIFACTS = {'tracks.png': 'image/png', 'summary.json': 'application/json'}
MAX_DIAGNOSTIC_JOBS_PER_SCAN = 30

class TrajectoryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    startFrame: int = Field(strict=True, ge=0)
    endFrame: int = Field(strict=True, ge=0)
    polygon: list[list[float]] = Field(min_length=3, max_length=64)

    @model_validator(mode='after')
    def validate_polygon(self):
        if not 2 <= self.endFrame - self.startFrame <= 120:
            raise ValueError('帧间隔必须为 2–120 帧')
        if any(len(p) != 2 or not all(math.isfinite(x) for x in p) for p in self.polygon):
            raise ValueError('区域坐标必须是有限的二维像素坐标')
        area = abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(self.polygon, self.polygon[1:] + self.polygon[:1]))) / 2
        if area < 16:
            raise ValueError('所选区域太小，请重新选择')
        return self


def load_metadata(store: ScanStore, scan_id: str) -> FrameMetadata:
    path = store.frame_metadata_path(scan_id)
    if path is None or store.video_path(scan_id) is None:
        raise ValueError('缺少视频或逐帧相机数据')
    return FrameMetadata.model_validate_json(path.read_text(encoding='utf-8'))


def validate_request(store: ScanStore, scan_id: str, request: TrajectoryRequest):
    metadata = load_metadata(store, scan_id)
    if request.endFrame >= len(metadata.frames):
        raise ValueError('帧编号超出录制范围')
    frame = metadata.frames[request.startFrame]
    if frame.trackingState != 'normal' or metadata.frames[request.endFrame].trackingState != 'normal':
        raise ValueError('起始和结束帧需要正常的相机跟踪')
    if any(not (0 <= x < frame.imageWidth and 0 <= y < frame.imageHeight) for x, y in request.polygon):
        raise ValueError('所选区域超出原始画面')
    return metadata


def get_frame_png(store: ScanStore, scan_id: str, index: int) -> bytes:
    metadata = load_metadata(store, scan_id)
    if not 0 <= index < len(metadata.frames):
        raise ValueError('帧编号超出录制范围')
    video = store.video_path(scan_id)
    selected = metadata.frames[index]
    if selected.imageWidth * selected.imageHeight > 4_000_000:
        raise ValueError('原始画面超过诊断支持的像素上限')
    probe_args = ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:frame=best_effort_timestamp_time', '-of', 'json', str(video)]
    args = ['ffmpeg', '-v', 'error', '-noautorotate', '-i', str(video), '-vf', f'select=eq(n\\,{index})', '-frames:v', '1', '-f', 'image2pipe', '-vcodec', 'png', '-']
    try:
        probe = json.loads(subprocess.run(probe_args, capture_output=True, timeout=40, check=True).stdout)
        frame = metadata.frames[index]
        stream = probe['streams'][0]
        times = probe['frames']
        if len(times) != len(metadata.frames):
            raise ValueError('视频帧数与相机数据不一致')
        stamp = float(times[index]['best_effort_timestamp_time'])
        if (stream['width'], stream['height']) != (frame.imageWidth, frame.imageHeight) or not math.isfinite(stamp) or abs(stamp - frame.videoTime) > 0.002:
            raise ValueError('视频尺寸或帧时间与相机数据不一致')
        result = subprocess.run(args, capture_output=True, timeout=40, check=True)
    except ValueError:
        raise
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError('无法提取视频帧，请检查视频和视频工具') from error
    if not result.stdout.startswith(b'\x89PNG\r\n\x1a\n'):
        raise RuntimeError('视频帧提取失败')
    return result.stdout


def default_runner(scan_dir: Path, output_dir: Path, *, start_index: int, end_index: int, polygon: list[list[float]]) -> dict:
    from m3l_backend.trajectory_diagnostic import run_diagnostic
    return run_diagnostic(scan_dir, output_dir, start_index=start_index, end_index=end_index, polygon=polygon)


def atomic_json(path: Path, value: dict):
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.status-', delete=False) as f:
            temporary = Path(f.name)
            json.dump(value, f, ensure_ascii=False, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

class TrajectoryManager:
    """One active diagnostic, sharing the single reconstruction worker."""
    def __init__(self, store: ScanStore, executor, runner: Callable = default_runner):
        self.store = store
        self.executor = executor
        self.runner = runner
        self.lock = threading.Lock()
        self.active = False

    def _job_dir(self, scan_id: str, job_id: str) -> Path | None:
        try:
            canonical = str(uuid.UUID(job_id))
        except (ValueError, TypeError, AttributeError):
            return None
        return self.store.scan_dir(scan_id) / 'trajectory-diagnostics' / canonical

    def submit(self, scan_id: str, request: TrajectoryRequest) -> dict:
        validate_request(self.store, scan_id, request)
        with self.lock:
            if self.active:
                raise RuntimeError('已有轨迹诊断在运行或排队，请稍后再试')
            job_root = self.store.scan_dir(scan_id) / 'trajectory-diagnostics'
            if job_root.exists() and sum(1 for child in job_root.iterdir() if child.is_dir()) >= MAX_DIAGNOSTIC_JOBS_PER_SCAN:
                raise RuntimeError('该扫描已达到 30 个轨迹诊断任务上限；请妥善管理已有结果')
            self.active = True
            job_id = str(uuid.uuid4())
            job = self._job_dir(scan_id, job_id)
            try:
                job.mkdir(parents=True, exist_ok=False)
                state = {'jobId': job_id, 'status': 'queued', 'message': '诊断已排队', 'summary': None, 'artifacts': {}}
                atomic_json(job / 'status.json', state)
                atomic_json(job / 'request.json', request.model_dump())
                self.executor.submit(self._run, scan_id, job_id, request)
                return state
            except Exception:
                self.active = False
                raise

    def _run(self, scan_id: str, job_id: str, request: TrajectoryRequest):
        job = self._job_dir(scan_id, job_id)
        state = {'jobId': job_id, 'status': 'running', 'message': '正在分析轨迹', 'summary': None, 'artifacts': {}}
        temp = job / 'artifacts.tmp'
        created_temp = False
        try:
            atomic_json(job / 'status.json', state)
            temp.mkdir(exist_ok=False)
            created_temp = True
            summary = self.runner(self.store.scan_dir(scan_id), temp, start_index=request.startFrame, end_index=request.endFrame, polygon=request.polygon)
            if not all((temp / name).is_file() for name in ARTIFACTS):
                raise RuntimeError('诊断没有生成完整结果')
            on_disk = json.loads((temp / 'summary.json').read_text(encoding='utf-8'))
            if not isinstance(summary, dict) or not isinstance(on_disk, dict) or summary != on_disk:
                raise RuntimeError('诊断摘要不完整')
            if not (temp / 'tracks.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
                raise RuntimeError('诊断图像无效')
            os.replace(temp, job / 'result')
            created_temp = False
            prefix = f'/api/scans/{scan_id}/trajectory-diagnostic/{job_id}/artifacts/'
            state.update(status='completed', message='诊断完成；轨迹仅为候选，不代表真实精度', summary=on_disk, artifacts={name: prefix + name for name in ARTIFACTS})
        except Exception as error:
            if created_temp:
                try:
                    shutil.rmtree(temp)
                except OSError:
                    logger.warning('Could not remove temporary diagnostic output for job %s', job_id)
            logger.exception('trajectory diagnostic failed for job %s', job_id)
            msg = str(error) if isinstance(error, ValueError) else '诊断失败，请检查输入数据或服务日志'
            state.update(status='failed', message=msg[:300], summary=None, artifacts={})
        finally:
            try:
                atomic_json(job / 'status.json', state)
            finally:
                with self.lock:
                    self.active = False

    def get(self, scan_id: str, job_id: str) -> dict | None:
        job = self._job_dir(scan_id, job_id)
        if job is None:
            return None
        try:
            return json.loads((job / 'status.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    def artifact(self, scan_id: str, job_id: str, name: str) -> Path | None:
        if name not in ARTIFACTS:
            return None
        state = self.get(scan_id, job_id)
        if not state or state.get('status') != 'completed':
            return None
        job = self._job_dir(scan_id, job_id)
        path = job / 'result' / name
        return path if path.is_file() else None

    def recover_interrupted(self):
        for path in self.store.root.glob('*/trajectory-diagnostics/*/status.json'):
            try:
                state = json.loads(path.read_text(encoding='utf-8'))
                if state.get('status') in ('queued', 'running'):
                    state.update(status='failed', message='服务重启，诊断已中断；请重新创建任务', summary=None, artifacts={})
                    atomic_json(path, state)
            except (OSError, ValueError):
                logger.warning('Could not recover trajectory diagnostic status')
