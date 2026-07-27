"""FastAPI app -- mounts upload, job, progress (SSE) and download routes.

Run with:
    uv run uvicorn backend.main:app --port 8000
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend import db
from backend.config import PROJECT_ROOT, ensure_dirs
from backend.routes import download, jobs, progress, upload


def create_app() -> FastAPI:
    ensure_dirs()
    db.init_db()

    app = FastAPI(
        title="Audio Noise Cleaner API",
        version="0.1.0",
        description=(
            "Chunked resumable uploads -> job queue -> FFmpeg worker that "
            "removes background noise from the AUDIO while the video stream "
            "is stream-copied bit-for-bit (and verified untouched)."
        ),
    )

    # Allow cross-origin calls (e.g. when the UI is served from another port).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(upload.router)
    app.include_router(jobs.router)
    app.include_router(progress.router)
    app.include_router(download.router)

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    # Web frontend: plain HTML/JS. Uploads use File.slice(), so the browser
    # reads chunks lazily from disk and memory stays flat at any file size
    # (unlike Streamlit, which buffers whole files in RAM).
    # Mounted last so /api/* routes take precedence.
    frontend_dir = PROJECT_ROOT / "frontend"
    if frontend_dir.exists():
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

    return app


app = create_app()
