"""Chunked, resumable upload endpoint (tus-style, pure Python).

The research notes suggest tus + tusd as a Go sidecar. To keep this a single
uv-managed Python project, this implements the same core ideas natively:

- the client splits the file into chunks and sends them one at a time;
- each chunk is appended straight to disk (RAM stays flat for any file size);
- the server tracks the byte offset, so an interrupted upload resumes from
  the last confirmed offset instead of restarting;
- an offset mismatch returns 409, exactly like tus, so the client re-syncs.

Protocol:
    POST   /api/uploads                 {filename, size} -> {upload_id, offset}
    GET    /api/uploads/{id}            -> {offset, size, complete}   (resume)
    PATCH  /api/uploads/{id}?offset=N   raw bytes body -> {offset, complete}
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.config import UPLOADS_DIR, ensure_dirs

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


class CreateUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    size: int = Field(gt=0, description="Total file size in bytes")


def upload_paths(upload_id: str) -> tuple[Path, Path]:
    """(data file, metadata file) for an upload id."""
    return UPLOADS_DIR / f"{upload_id}.bin", UPLOADS_DIR / f"{upload_id}.json"


def read_meta(upload_id: str) -> dict:
    _, meta_path = upload_paths(upload_id)
    if not meta_path.exists():
        raise HTTPException(status_code=404, detail="Upload not found")
    return json.loads(meta_path.read_text())


@router.post("")
def create_upload(body: CreateUploadRequest) -> dict:
    ensure_dirs()
    upload_id = uuid.uuid4().hex
    data_path, meta_path = upload_paths(upload_id)
    data_path.touch()
    meta_path.write_text(
        json.dumps(
            {
                "upload_id": upload_id,
                "filename": body.filename,
                "size": body.size,
                "created_at": time.time(),
            }
        )
    )
    return {"upload_id": upload_id, "offset": 0, "size": body.size}


@router.get("/{upload_id}")
def upload_status(upload_id: str) -> dict:
    meta = read_meta(upload_id)
    data_path, _ = upload_paths(upload_id)
    offset = data_path.stat().st_size if data_path.exists() else 0
    return {
        "upload_id": upload_id,
        "offset": offset,
        "size": meta["size"],
        "complete": offset == meta["size"],
    }


@router.patch("/{upload_id}")
async def append_chunk(upload_id: str, offset: int, request: Request) -> dict:
    """Append one chunk of raw bytes at `offset` (must match server state)."""
    meta = read_meta(upload_id)
    data_path, _ = upload_paths(upload_id)
    current = data_path.stat().st_size if data_path.exists() else 0
    if offset != current:
        # Client and server disagree -- client should GET the offset and resume.
        raise HTTPException(
            status_code=409,
            detail=f"Offset mismatch: server has {current}, client sent {offset}",
        )

    written = 0
    with open(data_path, "ab") as f:
        async for chunk in request.stream():  # streamed straight to disk
            f.write(chunk)
            written += len(chunk)

    new_offset = current + written
    if new_offset > meta["size"]:
        raise HTTPException(
            status_code=400,
            detail=f"Upload overflow: got {new_offset} bytes, expected {meta['size']}",
        )
    return {
        "upload_id": upload_id,
        "offset": new_offset,
        "complete": new_offset == meta["size"],
    }
