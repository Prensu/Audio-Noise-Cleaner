"""Spawn ffmpeg as a subprocess and parse its `-progress pipe:1` output.

ffmpeg emits key=value lines on stdout, e.g.:

    out_time_us=1234567
    speed=41.2x
    progress=continue

Note: due to a long-standing ffmpeg quirk, `out_time_ms` is ALSO microseconds,
so both keys are treated identically here.

Because the video stream is only COPIED (never re-encoded), jobs run at I/O
speed -- typically 20-100x realtime -- so progress moves fast.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

from backend.encoding.profiles import AudioFormat, Preset, build_command

ProgressCallback = Callable[[float], None]


class EncodeError(RuntimeError):
    pass


def run_encode(
    input_path: Path | str,
    output_path: Path | str,
    preset: Preset,
    fmt: AudioFormat,
    info: dict[str, Any],
    on_progress: Optional[ProgressCallback] = None,
) -> None:
    """Clean input_path -> output_path with the given preset and format.

    `info` is the dict returned by probe(). Calls on_progress(percent) as the
    job advances (0..99; the worker sets 100 only once fully complete).
    """
    input_path = Path(input_path)
    output_path = Path(output_path)
    duration: Optional[float] = info["duration"]

    cmd = build_command(
        input_path,
        output_path,
        preset,
        fmt,
        has_video=info["has_video"],
    )

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None

    # -loglevel error keeps stderr tiny, so reading stdout first cannot deadlock.
    for line in proc.stdout:
        key, _, value = line.strip().partition("=")
        if key in ("out_time_us", "out_time_ms"):
            try:
                seconds = int(value) / 1_000_000
            except ValueError:
                continue
            if duration and duration > 0 and on_progress is not None:
                on_progress(min(99.0, (seconds / duration) * 100.0))
        elif key == "progress" and value == "end" and on_progress is not None:
            on_progress(99.0)

    stderr = proc.stderr.read() if proc.stderr else ""
    returncode = proc.wait()
    if returncode != 0:
        output_path.unlink(missing_ok=True)  # don't leave partial outputs behind
        raise EncodeError(
            f"ffmpeg exited with code {returncode}: {stderr.strip()[-2000:]}"
        )
