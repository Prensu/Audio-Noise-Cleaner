"""Server-Sent Events stream for job progress.

Progress flows one way (server -> browser), so SSE is simpler than WebSockets.
The Streamlit frontend actually polls GET /api/jobs/{id} (Streamlit's rerun
model fits polling better), but this SSE endpoint is here for any browser/JS
client:

    const es = new EventSource(`/api/jobs/${id}/events`);
    es.onmessage = (e) => console.log(JSON.parse(e.data));
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from backend import db
from backend.routes.jobs import serialize_job

router = APIRouter(prefix="/api", tags=["progress"])


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str) -> StreamingResponse:
    if db.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def event_stream():
        while True:
            job = db.get_job(job_id)
            if job is None:
                break
            yield f"data: {json.dumps(serialize_job(job))}\n\n"
            if job["status"] in ("done", "error"):
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # tell nginx not to buffer the stream
        },
    )
