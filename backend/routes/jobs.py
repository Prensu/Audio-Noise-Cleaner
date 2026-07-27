"""Job endpoints: enqueue a cleaning job, check status, list presets/history.

Cleaning is never done inline in the upload request -- a job row is inserted
and the separate worker process picks it up, so the API stays responsive.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import db
from backend.config import VERIFY_LOSSLESS_DEFAULT
from backend.encoding.profiles import FORMATS, PRESETS
from backend.routes.upload import read_meta, upload_paths

router = APIRouter(prefix="/api", tags=["jobs"])

PUBLIC_JOB_FIELDS = (
    "id",
    "status",
    "stage",
    "profile",
    "audio_format",
    "original_filename",
    "input_size",
    "output_size",
    "progress",
    "verify",
    "verified",
    "noise_before",
    "noise_after",
    "error",
    "created_at",
    "started_at",
    "finished_at",
)


def serialize_job(job: dict[str, Any]) -> dict[str, Any]:
    out = {key: job.get(key) for key in PUBLIC_JOB_FIELDS}
    before, after = out["noise_before"], out["noise_after"]
    if before is not None and after is not None:
        # Positive = the background noise floor dropped by this many dB.
        out["noise_reduction_db"] = round(before - after, 1)
    else:
        out["noise_reduction_db"] = None
    return out


class CreateJobRequest(BaseModel):
    upload_id: str
    preset: str = "standard"
    audio_format: str = "flac"
    verify: Optional[bool] = None  # None -> use server default


@router.get("/presets")
def list_presets() -> dict[str, Any]:
    return {
        "presets": [
            {"name": p.name, "label": p.label, "description": p.description}
            for p in PRESETS.values()
        ],
        "formats": [
            {"name": f.name, "label": f.label} for f in FORMATS.values()
        ],
    }


@router.post("/jobs")
def create_job(body: CreateJobRequest) -> dict[str, Any]:
    if body.preset not in PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown preset {body.preset!r}. Available: {sorted(PRESETS)}",
        )
    if body.audio_format not in FORMATS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown audio format {body.audio_format!r}. Available: {sorted(FORMATS)}",
        )

    meta = read_meta(body.upload_id)
    data_path, _ = upload_paths(body.upload_id)
    actual = data_path.stat().st_size if data_path.exists() else 0
    if actual != meta["size"]:
        raise HTTPException(
            status_code=400,
            detail=f"Upload incomplete: {actual}/{meta['size']} bytes received",
        )

    verify = VERIFY_LOSSLESS_DEFAULT if body.verify is None else body.verify
    job = db.create_job(
        profile=body.preset,
        original_filename=meta["filename"],
        input_path=str(data_path),
        input_size=actual,
        verify=verify,
        audio_format=body.audio_format,
    )
    return serialize_job(job)


@router.get("/jobs")
def list_jobs(limit: int = 25) -> list[dict[str, Any]]:
    return [serialize_job(j) for j in db.list_jobs(limit=min(max(limit, 1), 200))]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return serialize_job(job)
