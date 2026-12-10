import asyncio
import os
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from .db import Database
from .models import SettingsStatus, SettingsUpdate
from .pipeline.process import find_media_executable
from .pipeline.remotion import get_remotion_status
from .projects import audio_router, clips_router, process_job, router as projects_router
from .worker import JobWorker


ROOT_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"


def _has_amf(ffmpeg: str) -> bool:
    try:
        encoders = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            check=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any("h264_amf" in line.split()[:2] for line in encoders.splitlines())


def create_app(data_dir: Path | None = None, *, run_worker: bool = True) -> FastAPI:
    if data_dir is None:
        data_dir = Path(os.environ.get("CLIPER_DATA_DIR", ROOT_DIR / "data"))
    db = Database(data_dir.resolve() / "cliper.sqlite3")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if sys.platform == "win32":
            loop = asyncio.get_running_loop()
            default_handler = loop.get_exception_handler()

            def _ignore_win_reset(active_loop: asyncio.AbstractEventLoop, context: dict) -> None:
                exc = context.get("exception")
                if isinstance(exc, ConnectionResetError) and getattr(exc, "winerror", None) == 10054:
                    return
                if default_handler is not None:
                    default_handler(active_loop, context)
                else:
                    active_loop.default_exception_handler(context)

            loop.set_exception_handler(_ignore_win_reset)

        db.initialize()
        worker = JobWorker(db, process_job)
        app.state.db = db
        app.state.worker = worker
        if run_worker:
            worker.start()
        try:
            yield
        finally:
            if run_worker:
                await run_in_threadpool(worker.stop)

    app = FastAPI(title="Cliper", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path == "/api/settings":
            errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
            return JSONResponse(status_code=422, content={"detail": errors})
        return await request_validation_exception_handler(request, exc)

    @app.get("/api/health")
    def health():
        ffmpeg = shutil.which(os.environ.get("CLIPER_FFMPEG", "ffmpeg")) or find_media_executable("ffmpeg")
        ffprobe = shutil.which(os.environ.get("CLIPER_FFPROBE", "ffprobe")) or find_media_executable("ffprobe")
        return {
            "ffmpeg": ffmpeg is not None,
            "ffprobe": ffprobe is not None,
            "yt_dlp": find_spec("yt_dlp") is not None,
            "video_encoder": ("h264_amf" if _has_amf(ffmpeg) else "libx264") if ffmpeg else None,
        }

    @app.get("/api/renderers")
    def read_renderers() -> dict:
        ffmpeg = shutil.which(os.environ.get("CLIPER_FFMPEG", "ffmpeg")) or find_media_executable("ffmpeg")
        settings = db.get_settings()
        return {
            "active_engine": settings.render_engine,
            "ffmpeg": {
                "available": ffmpeg is not None,
                "video_encoder": ("h264_amf" if _has_amf(ffmpeg) else "libx264") if ffmpeg else None,
            },
            "remotion": get_remotion_status(),
        }

    @app.get("/api/settings")
    def read_settings() -> SettingsStatus:
        return SettingsStatus.from_settings(db.get_settings())

    @app.put("/api/settings")
    def write_settings(settings: SettingsUpdate) -> SettingsStatus:
        return SettingsStatus.from_settings(db.update_settings(settings))

    @app.get("/api/jobs/{job_id}")
    def read_job(job_id: str):
        with db.connect() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return dict(job)

    app.include_router(projects_router)
    app.include_router(clips_router)
    app.include_router(audio_router)

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str, request: Request):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        target = (FRONTEND_DIST / path).resolve()
        if target.is_relative_to(FRONTEND_DIST.resolve()) and target.is_file():
            return FileResponse(target)
        index = FRONTEND_DIST / "index.html"
        if (not path or "text/html" in request.headers.get("accept", "")) and index.is_file():
            return FileResponse(index)
        raise HTTPException(status_code=404, detail="Page not found.")

    return app


app = create_app()
