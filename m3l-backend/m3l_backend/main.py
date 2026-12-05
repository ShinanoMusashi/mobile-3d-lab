import mimetypes
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from m3l_backend.schemas import FrameMetadata, MotionClip, ScanSummary
from m3l_backend.store import ScanStore

PREVIEW_PATH = Path(__file__).with_name("preview.html")
STATIC_DIR = Path(__file__).with_name("static")
mimetypes.add_type("text/javascript", ".js")


def default_data_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "scans"


def create_app(data_dir: Path | None = None) -> FastAPI:
    store = ScanStore(data_dir or default_data_dir())
    app = FastAPI(
        title="Mobile 3D Lab",
        version="0.1.0",
        description="Upload a scan video with one motion clip, then preview both.",
    )
    app.state.store = store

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
        return store.create(payload, clip, metadata_bytes)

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

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
