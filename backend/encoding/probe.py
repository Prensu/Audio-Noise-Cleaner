"""ffprobe wrapper + noise-floor measurement.

probe(): duration, whether there's a real video stream (album art doesn't
count), and audio details. Audio is REQUIRED here -- this app cleans audio.

measure_noise_floor(): estimates the background-noise level in dB using
FFmpeg's astats filter. "RMS trough" is the RMS of the quietest measurement
window; in typical recordings the quiet moments are pure background noise,
so it approximates the noise floor. More negative = quieter background.
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any, Optional

from backend.config import FFMPEG_BIN, FFPROBE_BIN


class ProbeError(RuntimeError):
    pass


def probe(input_path: Path | str) -> dict[str, Any]:
    cmd = [
        FFPROBE_BIN,
        "-v", "error",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        str(input_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise ProbeError(
            f"ffprobe failed for {input_path}: {result.stderr.strip()[-1000:]}"
        )
    data = json.loads(result.stdout)
    streams = data.get("streams", [])

    # A cover-art JPEG inside an mp3 shows up as a "video" stream with the
    # attached_pic disposition -- that is not real video.
    video = next(
        (
            s for s in streams
            if s.get("codec_type") == "video"
            and s.get("disposition", {}).get("attached_pic") != 1
        ),
        None,
    )
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise ProbeError(
            f"No audio stream found in {input_path} -- nothing to clean"
        )

    duration: Optional[float] = None
    candidates = (
        data.get("format", {}).get("duration"),
        (video or {}).get("duration"),
        audio.get("duration"),
    )
    for candidate in candidates:
        try:
            duration = float(candidate)  # type: ignore[arg-type]
            break
        except (TypeError, ValueError):
            continue

    return {
        "duration": duration,
        "has_video": video is not None,
        "video_codec": video.get("codec_name") if video else None,
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "pix_fmt": video.get("pix_fmt") if video else None,
        "has_audio": True,
        "audio_codec": audio.get("codec_name"),
        "sample_rate": audio.get("sample_rate"),
        "channels": audio.get("channels"),
    }


def measure_noise_floor(input_path: Path | str) -> Optional[float]:
    """Estimated noise floor (dB) of the first audio stream, or None.

    Non-fatal by design: measurement failures must never fail a job.
    """
    cmd = [
        FFMPEG_BIN,
        "-v", "info",
        "-nostdin",
        "-i", str(input_path),
        "-map", "0:a:0",
        "-af", "astats=measure_perchannel=none",
        "-f", "null",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    floor: Optional[float] = None
    for line in result.stderr.splitlines():
        # FFmpeg 8 prints "through" for the RMS trough statistic.
        if "RMS trough dB:" in line or "RMS through dB:" in line:
            value = line.rsplit(":", 1)[-1].strip()
            try:
                reading = float(value)
                if math.isfinite(reading):
                    floor = reading
            except ValueError:
                continue
    return floor
