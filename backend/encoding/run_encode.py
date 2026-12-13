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
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable, Optional

from backend.config import FFMPEG_BIN
from backend.encoding.probe import measure_noise_floor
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

    `info` is the dict returned by probe(). An optional noise_floor entry
    reuses the worker's first-track measurement. Progress runs from 0 to 99
    until the worker finishes verification.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)
    duration: Optional[float] = info["duration"]

    has_video = info["has_video"]
    rates = info.get("audio_rates") or [int(info.get("sample_rate") or 0)]
    tracks = []
    for index, rate in enumerate(rates if has_video else rates[:1]):
        # The worker already measured the first track for the job summary.
        if index == 0 and "noise_floor" in info:
            floor = info["noise_floor"]
        else:
            floor = measure_noise_floor(input_path, index)
        tracks.append((rate, floor))

    indexes = tuple(info.get("gpmd_indexes", ())) if has_video else ()
    with ExitStack() as stack:
        telemetry = None
        if indexes and fmt.name == "flac":
            workdir = stack.enter_context(TemporaryDirectory(dir=output_path.parent))
            telemetry = Path(workdir) / "gopro-telemetry.mp4"
            _extract_telemetry(input_path, indexes, telemetry)
        cmd = build_command(
            input_path, output_path, preset, fmt, has_video=has_video,
            audio_tracks=tracks, creation_time=info.get("creation_time"),
            gpmd_indexes=indexes, telemetry_file=telemetry,
        )
        _run_ffmpeg(cmd, output_path, duration, on_progress)


def _extract_telemetry(src: Path, indexes: tuple[int, ...], dest: Path) -> None:
    """Make an MP4 containing only timed GoPro packets for the MKV attachment."""
    cmd = [FFMPEG_BIN, "-nostdin", "-v", "error", "-i", str(src)]
    for index in indexes:
        cmd += ["-map", f"0:{index}"]
    cmd += ["-map_metadata", "-1", "-map_chapters", "-1",
            "-c:d", "copy", "-tag:d", "gpmd", str(dest)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise EncodeError(f"Could not preserve GoPro telemetry: {result.stderr[-1000:]}")


def _run_ffmpeg(
    cmd: list[str],
    output_path: Path,
    duration: Optional[float],
    on_progress: Optional[ProgressCallback],
) -> None:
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
