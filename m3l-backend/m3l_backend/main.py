"""扫描上传、预览和后台重建的 HTTP 接口。"""
import mimetypes
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from m3l_backend.schemas import FrameMetadata, MotionClip, ReconstructionStatus, ScanSummary
from m3l_backend.reconstruction import ReconstructionManager, ReconstructionRunner
from m3l_backend.da3_reconstruction import DA3Manager, DA3Request, DA3Status
from m3l_backend.object_reconstruction import ObjectManager, ObjectRequest, PreviewRequest
from m3l_backend.height_diagnostic import HeightDiagnostic, HeightRequest
from m3l_backend.store import ScanStore
from m3l_backend.trajectory_jobs import (ARTIFACTS, TrajectoryManager, TrajectoryRequest, default_runner, get_frame_png)

PREVIEW_PATH = Path(__file__).with_name("preview.html")
STATIC_DIR = Path(__file__).with_name("static")
# 浏览器应按 JavaScript 加载静态 .js，而不是默认的纯文本。
mimetypes.add_type("text/javascript", ".js")
logger = logging.getLogger(__name__)


def default_data_dir() -> Path:
    """扫描数据默认放在后端目录下的 data/scans。"""
    return Path(__file__).resolve().parent.parent / "data" / "scans"


def create_app(data_dir: Path | None = None, reconstruction_runner: ReconstructionRunner | None = None, trajectory_runner=None, da3_runner=None) -> FastAPI:
    """组装存储、单线程重建队列和全部扫描接口。"""
    store = ScanStore(data_dir or default_data_dir())
    reconstruction = ReconstructionManager(store, runner=reconstruction_runner)
    trajectory = TrajectoryManager(store, reconstruction.executor, runner=trajectory_runner or default_runner)
    da3 = DA3Manager(store, reconstruction.executor, runner=da3_runner)
    objects = ObjectManager(store, da3)
    height = HeightDiagnostic(store, objects)
    preview_slots = threading.BoundedSemaphore(2)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # 启动时把上次中断的任务标成失败；关闭时等当前子进程结束。
        reconstruction.recover_interrupted()
        trajectory.recover_interrupted()
        da3.recover_interrupted()
        try:
            yield
        finally:
            reconstruction.shutdown()

    app = FastAPI(
        title="Mobile 3D Lab",
        version="0.1.0",
        description="Upload a scan video with one motion clip, then preview both.",
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.reconstruction = reconstruction
    app.state.trajectory = trajectory
    app.state.da3 = da3

    @app.get("/", response_class=HTMLResponse)
    def preview() -> str:
        return PREVIEW_PATH.read_text(encoding="utf-8")

    @app.get("/api/scans", response_model=list[ScanSummary])
    def list_scans() -> list[ScanSummary]:
        return store.list_scans()

    @app.post("/api/scans", response_model=ScanSummary)
    async def create_scan(
        video: UploadFile = File(...),
        motion: str = Form(...),
        frame_metadata: UploadFile | None = File(default=None),
    ) -> ScanSummary:
        try:
            clip = MotionClip.model_validate_json(motion)
        except ValidationError as error:
            raise HTTPException(status_code=422, detail=error.errors()) from error
        metadata_bytes = None
        if frame_metadata is not None:
            metadata_bytes = await frame_metadata.read()
            try:
                FrameMetadata.model_validate_json(metadata_bytes)
            except ValidationError as error:
                raise HTTPException(
                    status_code=422, detail=error.errors(include_context=False, include_input=False)
                ) from error
        payload = await video.read()
        if not payload:
            raise HTTPException(status_code=422, detail="video is empty")
        summary = store.create(payload, clip, metadata_bytes)
        if metadata_bytes is not None:
            try:
                reconstruction.submit(summary.id)
            except Exception:
                # 上传已经成功。调度失败时不能当成又录了一次，只保留可重试的失败状态。
                logger.exception("Could not schedule scan reconstruction")
                try:
                    reconstruction._write(summary.id, ReconstructionStatus(
                        status="failed", message="无法启动后台重建，请检查服务后重试。"
                    ))
                except OSError:
                    logger.exception("Could not persist reconstruction failure")
        return summary

    @app.get("/api/scans/{scan_id}", response_model=ScanSummary)
    def get_scan(scan_id: str) -> ScanSummary:
        summary = store.get(scan_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return summary

    @app.get("/api/scans/{scan_id}/video")
    def get_video(scan_id: str) -> FileResponse:
        path = store.video_path(scan_id)
        if path is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return FileResponse(path, media_type="video/mp4", filename="scan.mp4")

    @app.get("/api/scans/{scan_id}/motion")
    def get_motion(scan_id: str) -> FileResponse:
        path = store.motion_path(scan_id)
        if path is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return FileResponse(path, media_type="application/json", filename="motion.json")

    @app.get("/api/scans/{scan_id}/frame-metadata")
    def get_frame_metadata(scan_id: str) -> FileResponse:
        path = store.frame_metadata_path(scan_id)
        if path is None:
            raise HTTPException(status_code=404, detail="frame metadata not found")
        return FileResponse(path, media_type="application/json", filename="frame_metadata.json")

    @app.get("/api/scans/{scan_id}/reconstruction", response_model=ReconstructionStatus)
    def get_reconstruction(scan_id: str) -> ReconstructionStatus:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return reconstruction.status(scan_id)

    @app.post("/api/scans/{scan_id}/reconstruction", response_model=ReconstructionStatus, status_code=202)
    def start_reconstruction(scan_id: str) -> ReconstructionStatus:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        try:
            return reconstruction.submit(scan_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/scans/{scan_id}/reconstruction/point-cloud")
    def get_point_cloud(scan_id: str) -> FileResponse:
        if store.get(scan_id) is None or reconstruction.status(scan_id).status != "completed":
            raise HTTPException(status_code=404, detail="point cloud not found")
        path = reconstruction.output_dir(scan_id) / "combined.ply"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="point cloud not found")
        return FileResponse(path, media_type="application/octet-stream", filename="point-cloud.ply")

    @app.get("/api/scans/{scan_id}/da3-reconstruction", response_model=DA3Status)
    def get_da3_reconstruction(scan_id: str) -> DA3Status:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return da3.status(scan_id)

    @app.post("/api/scans/{scan_id}/da3-reconstruction", response_model=DA3Status, status_code=202)
    def start_da3_reconstruction(scan_id: str, body: DA3Request) -> DA3Status:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        try:
            return da3.submit(scan_id, body)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/scans/{scan_id}/da3-reconstruction/history")
    def get_da3_history(scan_id: str) -> dict:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        return {"jobs": da3.history(scan_id)}

    @app.get("/api/scans/{scan_id}/da3-reconstruction/{job_id}/point-cloud")
    def get_da3_point_cloud(scan_id: str, job_id: str) -> FileResponse:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="point cloud not found")
        path = da3.point_cloud(scan_id, job_id)
        if path is None:
            raise HTTPException(status_code=404, detail="point cloud not found")
        return FileResponse(path, media_type="application/octet-stream", filename="da3-point-cloud.ply", headers={"Cache-Control": "no-store"})

    @app.post("/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-preview")
    def preview_object(scan_id: str, job_id: str, body: PreviewRequest) -> dict:
        try:
            return objects.preview(scan_id, job_id, body)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (OSError, RuntimeError) as error:
            logger.exception("Object preview failed")
            raise HTTPException(status_code=500, detail="目标预览失败，请检查扫描数据后重试") from error

    @app.post("/api/scans/{scan_id}/da3-reconstruction/{job_id}/height-diagnostic")
    def diagnose_height(scan_id: str, job_id: str, body: HeightRequest) -> dict:
        try:
            return height.run(scan_id, job_id, body)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (OSError, RuntimeError, KeyError, IndexError) as error:
            logger.exception("Height diagnostic failed")
            raise HTTPException(status_code=500, detail="高度诊断失败，请检查扫描数据后重试") from error

    @app.post("/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-reconstruction")
    def reconstruct_object(scan_id: str, job_id: str, body: ObjectRequest) -> dict:
        try:
            return objects.generate(scan_id, job_id, body)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (OSError, RuntimeError) as error:
            logger.exception("Object reconstruction failed")
            raise HTTPException(status_code=500, detail="目标点云生成失败，请检查扫描数据后重试") from error

    @app.get("/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-reconstruction/history")
    def object_history(scan_id: str, job_id: str) -> dict:
        try:
            return {"objects": objects.history(scan_id, job_id)}
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.delete("/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-preview/{preview_id}")
    def discard_object_preview(scan_id: str, job_id: str, preview_id: str) -> dict:
        try:
            objects.discard_preview(scan_id, job_id, preview_id)
            return {"discarded": True}
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/scans/{scan_id}/da3-reconstruction/{job_id}/object-reconstruction/{object_id}/{name}")
    def object_point_cloud(scan_id: str, job_id: str, object_id: str, name: str) -> FileResponse:
        if name not in ("point-cloud", "supported-point-cloud"):
            raise HTTPException(status_code=404, detail="point cloud not found")
        path = objects.artifact(scan_id, job_id, object_id, supported=name == "supported-point-cloud")
        if path is None:
            raise HTTPException(status_code=404, detail="point cloud not found")
        return FileResponse(path, media_type="application/octet-stream", filename="object-point-cloud.ply", headers={"Cache-Control": "no-store"})

    @app.get("/api/scans/{scan_id}/trajectory-diagnostic/frame")
    def trajectory_frame(scan_id: str, index: int = Query(ge=0)) -> Response:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        if not preview_slots.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="正在加载其他画面，请稍后重试")
        try:
            try:
                image = get_frame_png(store, scan_id, index)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            except RuntimeError as error:
                raise HTTPException(status_code=500, detail=str(error)) from error
        finally:
            preview_slots.release()
        return Response(content=image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/scans/{scan_id}/trajectory-diagnostic", status_code=202)
    def submit_trajectory(scan_id: str, body: TrajectoryRequest) -> dict:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        try:
            return trajectory.submit(scan_id, body)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/scans/{scan_id}/trajectory-diagnostic/{job_id}")
    def trajectory_status(scan_id: str, job_id: str) -> dict:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        state = trajectory.get(scan_id, job_id)
        if state is None:
            raise HTTPException(status_code=404, detail="diagnostic not found")
        return state

    @app.get("/api/scans/{scan_id}/trajectory-diagnostic/{job_id}/artifacts/{name}")
    def trajectory_artifact(scan_id: str, job_id: str, name: str) -> FileResponse:
        if store.get(scan_id) is None:
            raise HTTPException(status_code=404, detail="scan not found")
        path = trajectory.artifact(scan_id, job_id, name)
        if path is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        return FileResponse(path, media_type=ARTIFACTS[name], headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
