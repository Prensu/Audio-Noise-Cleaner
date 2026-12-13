"""Noise-reduction presets and audio output formats.

The whole point of this app: FFmpeg filters the AUDIO while the video stream
is stream-copied (`-c:v copy`) -- not re-encoded, not touched. Same bits, same
quality, and copying is nearly instant compared to re-encoding.

Filters used:
- highpass / lowpass: cut rumble and hiss outside the useful band
- afftdn: FFT denoiser for steady background noise (hiss, hum, fans, AC).
  nr = reduction in dB, nf = noise floor estimate in dB, tn=1 tracks the
  noise floor adaptively as it changes.
- loudnorm (voice preset only): EBU R128 loudness normalization so cleaned
  speech also comes out at a consistent, comfortable level.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from backend.config import FFMPEG_BIN


@dataclass(frozen=True)
class Preset:
    name: str
    label: str
    description: str
    reduction: int
    max_floor: int
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()

    def audio_filter(self, rate: int, measured: float | None) -> str:
        # Tracking can misclassify sustained louder noise as signal. Use a
        # bounded estimate per track when available, otherwise track live.
        if measured is not None and math.isfinite(measured) and measured >= -80:
            settings = f"nf={min(self.max_floor, measured):.2f}:tn=0"
        else:
            settings = f"nf={self.max_floor}:tn=1"
        denoise = f"afftdn=nr={self.reduction}:{settings}"

        # afftdn buffers two hops, each floor(sample_rate / 80) samples.
        # Flush the tail before trimming the latency. Subtract only our own
        # delay, preserving the original A/V offset and timestamp gaps.
        delay = 2 * (rate // 80)
        filters = list(self.before)
        if delay:
            filters.append(f"apad=pad_len={delay}")
        filters.append(denoise)
        if delay:
            filters.extend((f"atrim=start_sample={delay}", f"asetpts=PTS-round({delay}/SR/TB)"))
        return ",".join([*filters, *self.after])


PRESETS: dict[str, Preset] = {
    "light": Preset(
        name="light",
        label="Light (gentle hiss removal)",
        description=(
            "Gentle FFT denoising only. Safest choice: removes light hiss "
            "without touching the character of the audio."
        ),
        reduction=8, max_floor=-30,
    ),
    "standard": Preset(
        name="standard",
        label="Standard (hiss, hum, fans)",
        description=(
            "Rumble cut below 60 Hz plus calibrated FFT denoising. Good default "
            "for camera/phone footage with fan, AC or room noise."
        ),
        reduction=12, max_floor=-25, before=("highpass=f=60",),
    ),
    "strong": Preset(
        name="strong",
        label="Strong (noisy environments)",
        description=(
            "Aggressive: band-limits to 80 Hz-12 kHz and applies heavy FFT "
            "denoising. For loud constant noise; may dull the audio slightly."
        ),
        reduction=20, max_floor=-22, before=("highpass=f=80", "lowpass=f=12000"),
    ),
    "voice": Preset(
        name="voice",
        label="Voice (speech clean-up + leveling)",
        description=(
            "Tuned for talking videos: speech band-pass, denoising, then "
            "EBU R128 loudness normalization for consistent volume."
        ),
        reduction=18, max_floor=-25, before=("highpass=f=100", "lowpass=f=10000"),
        after=("loudnorm=I=-16:TP=-1.5:LRA=11",),
    ),
}


@dataclass(frozen=True)
class AudioFormat:
    name: str
    label: str
    audio_args: tuple[str, ...]
    video_container: str  # extension when the input has video
    audio_container: str  # extension for audio-only inputs
    mux_args: tuple[str, ...] = ()


FORMATS: dict[str, AudioFormat] = {
    "flac": AudioFormat(
        name="flac",
        label="FLAC -- lossless audio (MKV/FLAC out)",
        audio_args=("-c:a", "flac"),
        video_container=".mkv",
        audio_container=".flac",
    ),
    "aac": AudioFormat(
        name="aac",
        label="AAC 192 kbps -- plays anywhere (MP4/M4A out)",
        audio_args=("-c:a", "aac", "-b:a", "192k"),
        video_container=".mp4",
        audio_container=".m4a",
        mux_args=("-movflags", "+faststart"),
    ),
}


def get_preset(name: str) -> Preset:
    try:
        return PRESETS[name]
    except KeyError:
        raise ValueError(
            f"Unknown preset {name!r}. Available: {', '.join(sorted(PRESETS))}"
        ) from None


def get_format(name: str) -> AudioFormat:
    try:
        return FORMATS[name]
    except KeyError:
        raise ValueError(
            f"Unknown audio format {name!r}. Available: {', '.join(sorted(FORMATS))}"
        ) from None


def build_command(
    input_path: Path,
    output_path: Path,
    preset: Preset,
    fmt: AudioFormat,
    *,
    has_video: bool,
    audio_tracks: Sequence[tuple[int, float | None]] = ((0, None),),
    creation_time: str | None = None,
    gpmd_indexes: tuple[int, ...] = (),
    telemetry_file: Path | None = None,
) -> list[str]:
    """Build the full ffmpeg command for one cleaning job.

    Video (when present) is `-c:v copy` -- stream-copied, bit-identical.
    Only the audio goes through the filter chain and gets re-encoded.
    `-progress pipe:1` emits clean key=value progress lines on stdout.
    """
    cmd: list[str] = [
        FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-nostdin",
        "-loglevel", "error",
        "-i", str(input_path),
    ]
    if has_video:
        if fmt.name == "flac":
            # Matroska cannot mux a timed gpmd track. Keep it as an
            # extractable, data-only MP4 attachment with packet timings.
            cmd += ["-map", "0:v", "-map", "0:a", "-map", "0:s?", "-c", "copy"]
            if telemetry_file:
                cmd += ["-attach", str(telemetry_file),
                        "-metadata:s:t:0", "mimetype=application/mp4",
                        "-metadata:s:t:0", "filename=gopro-telemetry.mp4"]
        else:
            cmd += ["-map", "0:v", "-map", "0:a", "-c:v", "copy"]
            # Map only GoPro data. Other tracks such as tmcd may not mux.
            for index in gpmd_indexes:
                cmd += ["-map", f"0:{index}"]
            if gpmd_indexes:
                cmd += ["-c:d", "copy", "-tag:d", "gpmd"]
        if creation_time:
            cmd += ["-metadata", f"creation_time={creation_time}"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += list(fmt.audio_args)
    for index, (rate, floor) in enumerate(audio_tracks):
        cmd += [f"-filter:a:{index}", preset.audio_filter(rate, floor)]
    if has_video and fmt.mux_args:
        cmd += list(fmt.mux_args)
    cmd += ["-progress", "pipe:1", str(output_path)]
    return cmd
