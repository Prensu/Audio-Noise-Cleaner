"""Central configuration.

Everything is overridable with ANC_* environment variables so the same code
runs locally, in Docker, or behind a reverse proxy without edits.
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Storage layout
STORAGE_DIR = Path(os.environ.get("ANC_STORAGE_DIR", PROJECT_ROOT / "storage")).resolve()
UPLOADS_DIR = STORAGE_DIR / "uploads"    # chunked uploads are assembled here
OUTPUTS_DIR = STORAGE_DIR / "outputs"    # encoded results, served for download
DB_PATH = STORAGE_DIR / "jobs.sqlite3"   # SQLite job queue / status table

# API server
API_HOST = os.environ.get("ANC_API_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("ANC_API_PORT", "8000"))

# Upload chunk size (bytes) -- informational; the web client chunks client-side
CHUNK_SIZE = int(os.environ.get("ANC_CHUNK_SIZE", str(4 * 1024 * 1024)))

# Worker behaviour
WORKER_POLL_SECONDS = float(os.environ.get("ANC_WORKER_POLL_SECONDS", "2"))
CLEANUP_MAX_AGE_HOURS = float(os.environ.get("ANC_CLEANUP_MAX_AGE_HOURS", "24"))
CLEANUP_INTERVAL_SECONDS = 600
# Default for the per-job "verify the video is untouched" check.
VERIFY_LOSSLESS_DEFAULT = os.environ.get("ANC_VERIFY_VIDEO", "1") == "1"

# Binaries
FFMPEG_BIN = os.environ.get("ANC_FFMPEG_BIN", "ffmpeg")
FFPROBE_BIN = os.environ.get("ANC_FFPROBE_BIN", "ffprobe")

# Job store: Postgres when set (docker-compose sets this), SQLite file otherwise.
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("ANC_DATABASE_URL")


def ensure_dirs() -> None:
    """Create the storage directories if they don't exist yet."""
    for d in (STORAGE_DIR, UPLOADS_DIR, OUTPUTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
