"""Isolated, versioned DA3 jobs sharing the existing reconstruction worker."""
import json
import logging
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Annotated, Callable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from m3l_backend.reconstruction import published_result_is_complete
from m3l_backend.schemas import ReconstructionStatus
from m3l_backend.store import ScanStore
from m3l_backend.trajectory_jobs import atomic_json, load_metadata

logger = logging.getLogger(__name__)
MAX_RUNS_PER_SCAN = 20
FrameIndex = Annotated[int, Field(strict=True, ge=0)]
DA3Runner = Callable[[Path, Path, list[int] | None], None]


class DA3Request(BaseModel):
    model_config = ConfigDict(extra='forbid')
    frameIndices: list[FrameIndex] | None = Field(default=None, max_length=5)

    @model_validator(mode='after')
    def validate_indices(self):
        if self.frameIndices == []:
            self.frameIndices = None
        if self.frameIndices is not None:
            if len(self.frameIndices) < 3 or self.frameIndices != sorted(set(self.frameIndices)):
                raise ValueError('请选择 3–5 个严格递增且不重复的帧编号')
        return self


class DA3Status(ReconstructionStatus):
    jobId: str | None = None
    frameIndices: list[int] | None = None


def default_runner(scan_dir: Path, output_dir: Path, frame_indices: list[int] | None) -> None:
    """Use a separate configured environment; never download weights at request time."""
    backend = Path(__file__).resolve().parent.parent
    script = backend / 'scripts' / 'reconstruct_da3.py'
    python = Path(os.environ.get('M3L_DA3_PYTHON', sys.executable)).expanduser()
    model = Path(os.environ.get('M3L_DA3_MODEL_DIR', str(backend.parent / 'weights' / 'da3-small'))).expanduser()
    source = os.environ.get('M3L_DA3_SOURCE_DIR')
    if not python.is_file() or not script.is_file():
        raise RuntimeError('DA3 运行环境尚未配置')
    if not (model / 'model.safetensors').is_file() or not (model / 'config.json').is_file():
        raise RuntimeError('DA3 模型文件尚未配置')
    if source and not (Path(source).expanduser() / 'depth_anything_3').is_dir():
        raise RuntimeError('DA3 程序目录尚未配置')
    env = os.environ.copy()
    env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2')
    paths = [str(backend)]
    if source:
        paths.insert(0, str(Path(source).expanduser()))
    if env.get('PYTHONPATH'):
        paths.append(env['PYTHONPATH'])
    env['PYTHONPATH'] = os.pathsep.join(paths)
    command = [str(python), str(script), '--scan-dir', str(scan_dir), '--output-dir', str(output_dir), '--model-dir', str(model)]
    if frame_indices is not None:
        command.extend(['--frames', *map(str, frame_indices)])
    try:
        result = subprocess.run(command, cwd=backend, env=env, capture_output=True, text=True, timeout=1800, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('DA3 计算超时') from exc
    if result.returncode:
        logger.error('DA3 subprocess failed: %s', (result.stderr or result.stdout)[-2000:])
        raise RuntimeError('DA3 计算失败')


class DA3Manager:
    """One DA3 task may be queued or running; completed runs are never overwritten."""
    def __init__(self, store: ScanStore, executor, runner: DA3Runner | None = None):
        self.store, self.executor = store, executor
        self.runner = runner or default_runner
        self.lock = threading.Lock()
        self.active = False

    def _latest_path(self, scan_id: str) -> Path:
        return self.store.scan_dir(scan_id) / 'da3-reconstruction.json'

    def _run_dir(self, scan_id: str, job_id: str) -> Path | None:
        try:
            canonical = str(uuid.UUID(job_id))
        except (ValueError, TypeError, AttributeError):
            return None
        return self.store.scan_dir(scan_id) / 'da3-reconstruction-runs' / canonical

    def _write(self, scan_id: str, job_id: str, state: DA3Status) -> None:
        job = self._run_dir(scan_id, job_id)
        data = state.model_dump()
        atomic_json(job / 'status.json', data)
        atomic_json(self._latest_path(scan_id), data)

    def status(self, scan_id: str) -> DA3Status:
        path = self._latest_path(scan_id)
        if path.is_file():
            return DA3Status.model_validate_json(path.read_text(encoding='utf-8'))
        if self.store.frame_metadata_path(scan_id) is None:
            return DA3Status(status='unavailable', message='没有逐帧相机数据，无法生成 DA3 点云。')
        return DA3Status(status='unavailable', message='此扫描还没有生成 DA3 点云。')

    def submit(self, scan_id: str, request: DA3Request) -> DA3Status:
        metadata = load_metadata(self.store, scan_id)
        if metadata.coordinateSystem != 'arkit-world-y-up-meters':
            raise ValueError('目前 DA3 重建仅支持 iOS ARKit 相机数据')
        ids = request.frameIndices
        if ids is not None:
            if ids[-1] >= len(metadata.frames):
                raise ValueError('帧编号超出录制范围')
            if any(metadata.frames[i].trackingState != 'normal' for i in ids):
                raise ValueError('所选帧均须具有正常的相机跟踪')
        with self.lock:
            if self.active:
                raise ValueError('已有 DA3 任务在运行或排队，请稍后再试')
            root = self.store.scan_dir(scan_id) / 'da3-reconstruction-runs'
            if root.exists() and sum(1 for child in root.iterdir() if child.is_dir()) >= MAX_RUNS_PER_SCAN:
                raise ValueError('该扫描已达到 DA3 结果数量上限')
            job_id = str(uuid.uuid4())
            job = self._run_dir(scan_id, job_id)
            job.mkdir(parents=True, exist_ok=False)
            state = DA3Status(status='queued', message='DA3 点云已排队。', jobId=job_id, frameIndices=ids)
            self.active = True
            try:
                self._write(scan_id, job_id, state)
                self.executor.submit(self._run, scan_id, job_id, ids)
            except Exception:
                self.active = False
                try:
                    self._write(scan_id, job_id, DA3Status(status='failed', message='无法启动 DA3 任务，请重试。', jobId=job_id, frameIndices=ids))
                except OSError:
                    logger.exception('Could not persist DA3 submit failure')
                raise
            return state

    def _valid_result_indices(self, scan_id: str, job_id: str, requested: list[int] | None) -> list[int] | None:
        output = self._run_dir(scan_id, job_id) / 'result'
        if not published_result_is_complete(output):
            return None
        try:
            manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
            ids = [f['frameIndex'] for f in manifest['frameResults']]
            metadata = load_metadata(self.store, scan_id)
            if (any(type(i) is not int or i < 0 for i in ids) or ids != sorted(set(ids))
                    or any(i >= len(metadata.frames) or metadata.frames[i].trackingState != 'normal' for i in ids)
                    or (requested is not None and ids != requested)):
                return None
            return ids
        except (OSError, TypeError, ValueError, KeyError):
            return None

    def _run(self, scan_id: str, job_id: str, ids: list[int] | None) -> None:
        state = DA3Status(status='running', message='正在生成实验性 DA3 点云。', jobId=job_id, frameIndices=ids)
        try:
            self._write(scan_id, job_id, state)
            self.runner(self.store.scan_dir(scan_id), self._run_dir(scan_id, job_id) / 'result', ids)
            actual = self._valid_result_indices(scan_id, job_id, ids)
            if actual is None:
                raise RuntimeError('DA3 output incomplete')
            state = DA3Status(status='completed', message='DA3 实验点云已生成；精度尚未验证。', jobId=job_id,
                              frameIndices=actual, pointCloudUrl=f'/api/scans/{scan_id}/da3-reconstruction/{job_id}/point-cloud')
        except Exception:
            logger.exception('DA3 reconstruction failed for job %s', job_id)
            state = DA3Status(status='failed', message='DA3 点云生成失败，请检查帧数据或服务配置后重试。', jobId=job_id, frameIndices=ids)
        finally:
            try:
                self._write(scan_id, job_id, state)
            finally:
                with self.lock:
                    self.active = False

    def point_cloud(self, scan_id: str, job_id: str) -> Path | None:
        job = self._run_dir(scan_id, job_id)
        if job is None:
            return None
        try:
            state = DA3Status.model_validate_json((job / 'status.json').read_text(encoding='utf-8'))
            if state.status != 'completed' or state.jobId != job.name or self._valid_result_indices(scan_id, job.name, state.frameIndices) is None:
                return None
            return job / 'result' / 'combined.ply'
        except (OSError, ValueError):
            return None

    def history(self, scan_id: str) -> list[dict]:
        """List intact completed runs without changing latest or exposing local paths.

        The result manifest is written once as the job is published, so its mtime
        provides a stable completion-order approximation across status recovery.
        """
        root = self.store.scan_dir(scan_id) / 'da3-reconstruction-runs'
        if not root.is_dir():
            return []
        completed = []
        for job in root.iterdir():
            try:
                if not job.is_dir() or self._run_dir(scan_id, job.name) != job:
                    continue
                state = DA3Status.model_validate_json((job / 'status.json').read_text(encoding='utf-8'))
                if state.status != 'completed' or state.jobId != job.name:
                    continue
                indices = self._valid_result_indices(scan_id, job.name, state.frameIndices)
                if indices is None:
                    continue
                stamp = (job / 'result' / 'manifest.json').stat().st_mtime_ns
                item = {'jobId': job.name, 'frameIndices': indices, 'status': 'completed',
                        'pointCloudUrl': f'/api/scans/{scan_id}/da3-reconstruction/{job.name}/point-cloud'}
                completed.append((stamp, job.name, item))
            except (OSError, ValueError, TypeError, KeyError):
                logger.warning('Could not inspect DA3 history entry %s', job.name)
        completed.sort(key=lambda entry: (-entry[0], entry[1]))
        return [entry[2] for entry in completed[:MAX_RUNS_PER_SCAN]]

    def recover_interrupted(self) -> None:
        for status_path in self.store.root.glob('*/da3-reconstruction-runs/*/status.json'):
            try:
                state = DA3Status.model_validate_json(status_path.read_text(encoding='utf-8'))
                job_id, scan_id = status_path.parent.name, status_path.parent.parent.parent.name
                if self._run_dir(scan_id, job_id) != status_path.parent or state.jobId != job_id:
                    continue
                if state.status in ('queued', 'running', 'completed'):
                    actual = self._valid_result_indices(scan_id, job_id, state.frameIndices)
                    if actual is not None:
                        state = DA3Status(status='completed', message='DA3 实验点云已生成；精度尚未验证。', jobId=job_id,
                                          frameIndices=actual, pointCloudUrl=f'/api/scans/{scan_id}/da3-reconstruction/{job_id}/point-cloud')
                    else:
                        state = DA3Status(status='failed', message='服务重启或结果不完整，DA3 任务未完成；可重新生成。', jobId=job_id, frameIndices=state.frameIndices)
                    atomic_json(status_path, state.model_dump())
                latest = self._latest_path(scan_id)
                if latest.is_file():
                    current = DA3Status.model_validate_json(latest.read_text(encoding='utf-8'))
                    if current.jobId == job_id:
                        atomic_json(latest, state.model_dump())
            except (OSError, ValueError, TypeError, KeyError):
                logger.warning('Could not recover DA3 job %s', status_path.parent.name)
