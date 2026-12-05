"""Single-process, serial background reconstruction of uploaded scans."""
import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from m3l_backend.schemas import ReconstructionStatus
from m3l_backend.store import ScanStore

ReconstructionRunner = Callable[[Path, Path], None]


def published_result_is_complete(output_dir: Path) -> bool:
    """Check the atomically published, current-version raw-overlay output."""
    try:
        manifest = json.loads((output_dir / 'manifest.json').read_text(encoding='utf-8'))
        frames = manifest['frameResults']
        selected_count = manifest['automaticSelection']['selectedFrameCount']
        if not isinstance(frames, list) or not 3 <= len(frames) <= 5 or selected_count != len(frames):
            return False
        total = 0
        for frame in frames:
            count, name = frame['pointCount'], frame['ply']
            if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
                return False
            if not isinstance(name, str) or Path(name).name != name or not (output_dir / name).is_file():
                return False
            total += count
        path = output_dir / 'combined.ply'
        with path.open('rb') as file:
            header = file.read(8192)
        marker = b'end_header\n'
        end = header.find(marker)
        if end < 0:
            return False
        header = header[:end + len(marker)].decode('ascii').splitlines()
        expected = ['ply', 'format binary_little_endian 1.0', f'element vertex {total}',
                    'property float x', 'property float y', 'property float z',
                    'property uchar red', 'property uchar green', 'property uchar blue', 'end_header']
        return header == expected and path.stat().st_size == end + len(marker) + 15 * total
    except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError):
        return False


def default_runner(scan_dir: Path, output_dir: Path) -> None:
    backend = Path(__file__).resolve().parent.parent
    default_python = backend / '.venv-reconstruction' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    python = Path(os.environ.get('M3L_RECON_PYTHON', str(default_python))).expanduser()
    model = Path(os.environ.get('M3L_RECON_MODEL_DIR', str(backend.parent / 'weights' / 'depth-anything-v2-metric-indoor-small'))).expanduser()
    script = backend / 'scripts' / 'reconstruct_scan.py'
    if not python.is_file():
        raise RuntimeError('重建环境未配置：找不到重建 Python，请按照后端文档安装或设置 M3L_RECON_PYTHON。')
    if not (model / 'model.safetensors').is_file():
        raise RuntimeError('找不到深度模型权重，请按照后端文档设置 M3L_RECON_MODEL_DIR。')
    if not script.is_file():
        raise RuntimeError('找不到重建脚本，请检查后端安装。')
    env = os.environ.copy()
    env['HF_HUB_OFFLINE'] = '1'
    env['TRANSFORMERS_OFFLINE'] = '1'
    try:
        result = subprocess.run(
            [str(python), str(script), '--scan-dir', str(scan_dir), '--output-dir', str(output_dir), '--model-dir', str(model)],
            cwd=backend, env=env, capture_output=True, text=True, timeout=1800, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('重建超时，请检查扫描长度和计算环境。') from error
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError('点云生成失败' + (f'：{detail[-1600:]}' if detail else '。'))


class ReconstructionManager:
    """One worker per backend process. Do not start multiple server workers."""
    def __init__(self, store: ScanStore, runner: ReconstructionRunner | None = None) -> None:
        self.store = store
        self.runner = runner or default_runner
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='reconstruction')
        self.lock = threading.Lock()

    def _scan_dir(self, scan_id: str) -> Path:
        return self.store.scan_dir(scan_id)

    def _status_file(self, scan_id: str) -> Path:
        return self._scan_dir(scan_id) / 'reconstruction.json'

    def output_dir(self, scan_id: str) -> Path:
        return self._scan_dir(scan_id) / 'reconstruction-result'

    def _write(self, scan_id: str, state: ReconstructionStatus) -> None:
        path = self._status_file(scan_id)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.reconstruction-', delete=False) as file:
                temporary = Path(file.name)
                file.write(state.model_dump_json())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def status(self, scan_id: str) -> ReconstructionStatus:
        path = self._status_file(scan_id)
        if path.is_file():
            return ReconstructionStatus.model_validate_json(path.read_text(encoding='utf-8'))
        if self.store.frame_metadata_path(scan_id) is None:
            return ReconstructionStatus(status='unavailable', message='没有逐帧相机数据，无法自动生成点云。')
        return ReconstructionStatus(status='unavailable', message='此扫描还没有生成点云。')

    def submit(self, scan_id: str) -> ReconstructionStatus:
        with self.lock:
            if self.store.frame_metadata_path(scan_id) is None:
                raise ValueError('没有逐帧相机数据，无法生成点云。')
            current = self.status(scan_id)
            if current.status in ('queued', 'running', 'completed'):
                raise ValueError('扫描已经在处理或已生成点云。')
            if self.output_dir(scan_id).exists():
                raise ValueError('重建输出目录已存在，请检查结果；为避免覆盖，不能重试。')
            queued = ReconstructionStatus(status='queued', message='已排队，等待生成点云。')
            self._write(scan_id, queued)
            try:
                self.executor.submit(self._run, scan_id)
            except RuntimeError as error:
                self._write(scan_id, ReconstructionStatus(status='failed', message='后台任务不可用，请重启服务。'))
                raise ValueError('后台任务不可用，请重启服务。') from error
            return queued

    def _run(self, scan_id: str) -> None:
        try:
            self._write(scan_id, ReconstructionStatus(status='running', message='正在生成点云。'))
            output = self.output_dir(scan_id)
            self.runner(self._scan_dir(scan_id), output)
            if not published_result_is_complete(output):
                raise RuntimeError('重建程序没有生成完整点云结果，请检查输出目录。')
            self._write(scan_id, ReconstructionStatus(
                status='completed', message='点云已生成。',
                pointCloudUrl=f'/api/scans/{scan_id}/reconstruction/point-cloud',
            ))
        except Exception as error:
            self._write(scan_id, ReconstructionStatus(status='failed', message=str(error)[:2000] or '点云生成失败。'))

    def recover_interrupted(self) -> None:
        # A restarted process has no in-memory worker queue. Do not silently
        # resume jobs or overwrite any partially published output.
        for path in self.store.root.glob('*/reconstruction.json'):
            try:
                state = ReconstructionStatus.model_validate_json(path.read_text(encoding='utf-8'))
                if state.status in ('queued', 'running'):
                    scan_id = path.parent.name
                    if published_result_is_complete(self.output_dir(scan_id)):
                        self._write(scan_id, ReconstructionStatus(
                            status='completed', message='点云已生成。',
                            pointCloudUrl=f'/api/scans/{scan_id}/reconstruction/point-cloud',
                        ))
                    else:
                        detail = ('扫描目录内 reconstruction-result 不完整，请备份或移走该目录后重试。'
                                  if self.output_dir(scan_id).exists()
                                  else '可在服务正常启动后重试。')
                        self._write(scan_id, ReconstructionStatus(status='failed', message=f'服务重启，之前的重建任务已中断；{detail}'))
            except (OSError, ValueError):
                continue

    def shutdown(self) -> None:
        # Let the active subprocess finish before a restart can touch its output.
        # Queued work is canceled and will be marked interrupted on next startup.
        self.executor.shutdown(wait=True, cancel_futures=True)
