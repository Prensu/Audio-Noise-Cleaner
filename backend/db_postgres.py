"""Postgres job store (psycopg 3). Active when DATABASE_URL is set.

Job claiming uses `FOR UPDATE SKIP LOCKED` -- the standard Postgres work-queue
pattern -- so any number of parallel workers can run without double-picking.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Optional

import psycopg
from psycopg.rows import dict_row

from backend.config import DATABASE_URL

_TABLE = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'queued',        -- queued | processing | done | error
    stage TEXT NOT NULL DEFAULT 'queued',         -- queued | probing | encoding | verifying | done | error
    profile TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    input_path TEXT NOT NULL,
    output_path TEXT,
    input_size BIGINT,
    output_size BIGINT,
    progress DOUBLE PRECISION NOT NULL DEFAULT 0,
    verify INTEGER NOT NULL DEFAULT 1,
    audio_format TEXT NOT NULL DEFAULT 'flac',    -- flac (lossless) | aac (192k)
    noise_before DOUBLE PRECISION,                -- input noise floor estimate (dB, RMS trough)
    noise_after DOUBLE PRECISION,                 -- output noise floor estimate (dB)
    verified INTEGER,                             -- NULL = not checked, 1 = video untouched, 0 = mismatch
    error TEXT,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    started_at DOUBLE PRECISION,
    finished_at DOUBLE PRECISION
)
"""
_INDEX = "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs (status, created_at)"


def _connect() -> psycopg.Connection:
    assert DATABASE_URL, "db_postgres imported without DATABASE_URL"
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True)


def init_db(retries: int = 30) -> None:
    """Create the schema. Retries while Postgres boots (docker-compose)."""
    for attempt in range(retries):
        try:
            with _connect() as conn:
                conn.execute(_TABLE)
                conn.execute(_INDEX)
            return
        except psycopg.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(1)


def create_job(
    *,
    profile: str,
    original_filename: str,
    input_path: str,
    input_size: int,
    verify: bool = True,
    audio_format: str = "flac",
) -> dict[str, Any]:
    job_id = uuid.uuid4().hex
    now = time.time()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO jobs (id, profile, original_filename, input_path, input_size,"
            " verify, audio_format, created_at, updated_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (job_id, profile, original_filename, input_path, input_size,
             int(verify), audio_format, now, now),
        )
    job = get_job(job_id)
    assert job is not None
    return job


def get_job(job_id: str) -> Optional[dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()
        return dict(row) if row else None


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT %s", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def update_job(job_id: str, **fields: Any) -> None:
    """Update columns on a job. Only called with code-controlled field names."""
    if not fields:
        return
    fields["updated_at"] = time.time()
    assignments = ", ".join(f"{key} = %s" for key in fields)
    with _connect() as conn:
        conn.execute(
            f"UPDATE jobs SET {assignments} WHERE id = %s",
            (*fields.values(), job_id),
        )


def claim_next_job() -> Optional[dict[str, Any]]:
    """Atomically claim the oldest queued job (SKIP LOCKED work-queue pattern)."""
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "UPDATE jobs SET status = 'processing', stage = 'starting',"
            " started_at = %s, updated_at = %s"
            " WHERE id = (SELECT id FROM jobs WHERE status = 'queued'"
            "             ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)"
            " RETURNING *",
            (now, now),
        ).fetchone()
        return dict(row) if row else None
