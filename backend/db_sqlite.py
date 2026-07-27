"""SQLite-backed job store.

This is the small-scale replacement for Redis + BullMQ from the research notes:
a `jobs` table tracking status, plus a worker loop polling it every few
seconds. The claim is done with a single atomic UPDATE so multiple workers can
run in parallel without double-picking a job. Swap in a real queue later if
throughput demands it -- the worker interface stays the same.
"""
from __future__ import annotations

import sqlite3
import time
import uuid
from typing import Any, Optional

from backend.config import DB_PATH, ensure_dirs

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'queued',        -- queued | processing | done | error
    stage TEXT NOT NULL DEFAULT 'queued',         -- queued | probing | analyzing | cleaning | verifying | measuring | done | error
    profile TEXT NOT NULL,                        -- noise-reduction preset name
    original_filename TEXT NOT NULL,
    input_path TEXT NOT NULL,
    output_path TEXT,
    input_size INTEGER,
    output_size INTEGER,
    progress REAL NOT NULL DEFAULT 0,
    verify INTEGER NOT NULL DEFAULT 1,
    audio_format TEXT NOT NULL DEFAULT 'flac',    -- flac (lossless) | aac (192k)
    noise_before REAL,                            -- input noise floor estimate (dB, RMS trough)
    noise_after REAL,                             -- output noise floor estimate (dB)
    verified INTEGER,                             -- NULL = not checked, 1 = video untouched, 0 = mismatch
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs (status, created_at);
"""


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db() -> None:
    conn = _connect()
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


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
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO jobs (id, profile, original_filename, input_path, input_size,"
            " verify, audio_format, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job_id, profile, original_filename, input_path, input_size,
             int(verify), audio_format, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    job = get_job(job_id)
    assert job is not None
    return job


def get_job(job_id: str) -> Optional[dict[str, Any]]:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_job(job_id: str, **fields: Any) -> None:
    """Update columns on a job. Only called with code-controlled field names."""
    if not fields:
        return
    fields["updated_at"] = time.time()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    conn = _connect()
    try:
        conn.execute(
            f"UPDATE jobs SET {assignments} WHERE id = ?",
            (*fields.values(), job_id),
        )
        conn.commit()
    finally:
        conn.close()


def claim_next_job() -> Optional[dict[str, Any]]:
    """Atomically claim the oldest queued job (safe with multiple workers)."""
    now = time.time()
    conn = _connect()
    try:
        row = conn.execute(
            "UPDATE jobs SET status = 'processing', stage = 'starting',"
            " started_at = ?, updated_at = ?"
            " WHERE id = (SELECT id FROM jobs WHERE status = 'queued'"
            "             ORDER BY created_at LIMIT 1)"
            " RETURNING *",
            (now, now),
        ).fetchone()
        conn.commit()
        return dict(row) if row else None
    finally:
        conn.close()
