import mimetypes
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from m3l_backend.schemas import FrameMetadata, MotionClip, ReconstructionStatus, ScanSummary
from m3l_backend.reconstruction import ReconstructionManager, ReconstructionRunner
from m3l_backend.store import ScanStore

PREVIEW_PATH = Path(__file__).with_name("preview.html")
STATIC_DIR = Path(__file__).with_name("static")
mimetypes.add_type("text/javascript", ".js")
logger = logging.getLogger(__name__)


def default_data_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "scans"


def create_app(data_dir: Path | None = None, reconstruction_runner: ReconstructionRunner | None = None) -> FastAPI:
    store = ScanStore(data_dir or default_data_dir())
    reconstruction = ReconstructionManager(store, runner=reconstruction_runner)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        reconstruction.recover_interrupted()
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
                # Upload has already succeeded; never turn it into a duplicate
                # recording if scheduling fails. Preserve an actionable state.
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

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
