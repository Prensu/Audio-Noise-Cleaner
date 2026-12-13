"""Cleaning worker -- runs as its OWN process, separate from the API server,
so a long job never blocks new uploads.

    uv run python -m backend.worker

Loop: claim the oldest queued job -> probe -> measure input noise floor ->
clean audio with FFmpeg (video stream-copied, bit-identical) -> verify the
video really is untouched -> measure output noise floor -> mark done ->
delete the consumed upload. A periodic cleanup pass deletes storage files
older than ANC_CLEANUP_MAX_AGE_HOURS.

You can run several workers in parallel -- job claiming is atomic.
"""
from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import Any

from backend import db
from backend.config import (
    CLEANUP_INTERVAL_SECONDS,
    CLEANUP_MAX_AGE_HOURS,
    OUTPUTS_DIR,
    UPLOADS_DIR,
    WORKER_POLL_SECONDS,
    ensure_dirs,
)
from backend.encoding.probe import measure_noise_floor, probe
from backend.encoding.profiles import get_format, get_preset
from backend.encoding.run_encode import EncodeError, run_encode
from backend.encoding.verify import verify_lossless


def process_job(job: dict[str, Any]) -> None:
    job_id = job["id"]
    input_path = Path(job["input_path"])
    if not input_path.exists():
        raise EncodeError(f"Input file missing: {input_path}")

    preset = get_preset(job["profile"])
    fmt = get_format(job["audio_format"])

    db.update_job(job_id, stage="probing")
    info = probe(input_path)

    ext = fmt.video_container if info["has_video"] else fmt.audio_container
    output_path = OUTPUTS_DIR / f"{job_id}{ext}"

    db.update_job(job_id, stage="analyzing", output_path=str(output_path))
    noise_before = measure_noise_floor(input_path)
    info["noise_floor"] = noise_before

    # Throttle DB writes: at most ~1/second or every full percent.
    last = {"pct": -1.0, "at": 0.0}

    def on_progress(pct: float) -> None:
        now = time.time()
        if pct - last["pct"] >= 1.0 or now - last["at"] >= 1.0:
            last["pct"], last["at"] = pct, now
            db.update_job(job_id, stage="cleaning", progress=round(pct, 1))

    run_encode(input_path, output_path, preset, fmt, info, on_progress=on_progress)
    kind = "video" if info["has_video"] else "audio-only"
    print(
        f"[worker] cleaned {job['original_filename']} ({kind}, "
        f"preset={preset.name}, audio={fmt.name})",
        flush=True,
    )

    # The video stream was only copied -- prove it by hashing the compressed
    # video bitstream of both files (fast: nothing is decoded). Audio-only
    # inputs have nothing to check. A mismatch would indicate a real bug, but
    # we still deliver the output and surface a warning instead of failing.
    verified = None
    if job["verify"] and info["has_video"]:
        db.update_job(job_id, stage="verifying", progress=97.0)
        verified = 1 if verify_lossless(input_path, output_path) else 0
        if verified == 0:
            print(
                f"[worker] WARNING: video bitstream hash mismatch for "
                f"{job['original_filename']} -- delivering output anyway",
                flush=True,
            )

    db.update_job(job_id, stage="measuring", progress=99.0)
    noise_after = measure_noise_floor(output_path)

    db.update_job(
        job_id,
        status="done",
        stage="done",
        progress=100.0,
        output_size=output_path.stat().st_size,
        verified=verified,
        noise_before=noise_before,
        noise_after=noise_after,
        finished_at=time.time(),
    )

    # Job succeeded -- clean up the consumed upload.
    input_path.unlink(missing_ok=True)
    input_path.with_suffix(".json").unlink(missing_ok=True)


def cleanup_old_files(max_age_hours: float = CLEANUP_MAX_AGE_HOURS) -> int:
    """Delete storage files older than N hours (abandoned uploads, old outputs)."""
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    for directory in (UPLOADS_DIR, OUTPUTS_DIR):
        if not directory.exists():
            continue
        for path in directory.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    if removed:
        print(f"[worker] cleanup removed {removed} old file(s)", flush=True)
    return removed


def main() -> None:
    ensure_dirs()
    db.init_db()
    print(
        f"[worker] started (poll={WORKER_POLL_SECONDS}s, "
        f"cleanup>{CLEANUP_MAX_AGE_HOURS}h). Ctrl+C to stop.",
        flush=True,
    )
    last_cleanup = 0.0
    while True:
        job = db.claim_next_job()
        if job is not None:
            print(
                f"[worker] job {job['id'][:8]}: {job['original_filename']} "
                f"-> preset={job['profile']}, audio={job['audio_format']}",
                flush=True,
            )
            try:
                process_job(job)
                print(f"[worker] job {job['id'][:8]} done", flush=True)
            except Exception as exc:  # noqa: BLE001 -- job errors must not kill the loop
                traceback.print_exc()
                db.update_job(
                    job["id"],
                    status="error",
                    stage="error",
                    error=str(exc)[-2000:],
                    finished_at=time.time(),
                )
        else:
            time.sleep(WORKER_POLL_SECONDS)

        if time.time() - last_cleanup > CLEANUP_INTERVAL_SECONDS:
            cleanup_old_files()
            last_cleanup = time.time()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[worker] stopped", flush=True)
