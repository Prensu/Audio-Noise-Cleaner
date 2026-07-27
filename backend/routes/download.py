"""Download endpoint for finished encodes (Range-aware via FileResponse)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from backend import db

router = APIRouter(prefix="/api", tags=["download"])


@router.get("/jobs/{job_id}/download")
def download(job_id: str) -> FileResponse:
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job["status"] != "done" or not job["output_path"]:
        raise HTTPException(
            status_code=409, detail=f"Job is not finished (status: {job['status']})"
        )
    output_path = Path(job["output_path"])
    if not output_path.exists():
        raise HTTPException(
            status_code=410, detail="Output file no longer exists (cleaned up?)"
        )

    media_types = {
        ".mkv": "video/x-matroska",
        ".mp4": "video/mp4",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
    }
    # e.g. holiday.mov -> holiday.mkv, podcast.wav -> podcast.flac
    nice_name = Path(job["original_filename"]).stem + output_path.suffix
    return FileResponse(
        output_path,
        filename=nice_name,
        media_type=media_types.get(output_path.suffix, "application/octet-stream"),
    )
