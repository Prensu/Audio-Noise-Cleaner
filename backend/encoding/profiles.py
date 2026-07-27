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

from dataclasses import dataclass
from pathlib import Path

from backend.config import FFMPEG_BIN


@dataclass(frozen=True)
class Preset:
    name: str
    label: str
    description: str
    afilter: str  # the ffmpeg -af filter chain


PRESETS: dict[str, Preset] = {
    "light": Preset(
        name="light",
        label="Light (gentle hiss removal)",
        description=(
            "Gentle FFT denoising only. Safest choice: removes light hiss "
            "without touching the character of the audio."
        ),
        afilter="afftdn=nr=8:nf=-30:tn=1",
    ),
    "standard": Preset(
        name="standard",
        label="Standard (hiss, hum, fans)",
        description=(
            "Rumble cut below 60 Hz plus adaptive FFT denoising. Good default "
            "for camera/phone footage with fan, AC or room noise."
        ),
        afilter="highpass=f=60,afftdn=nr=12:nf=-25:tn=1",
    ),
    "strong": Preset(
        name="strong",
        label="Strong (noisy environments)",
        description=(
            "Aggressive: band-limits to 80 Hz-12 kHz and applies heavy FFT "
            "denoising. For loud constant noise; may dull the audio slightly."
        ),
        afilter="highpass=f=80,lowpass=f=12000,afftdn=nr=20:nf=-22:tn=1",
    ),
    "voice": Preset(
        name="voice",
        label="Voice (speech clean-up + leveling)",
        description=(
            "Tuned for talking videos: speech band-pass, denoising, then "
            "EBU R128 loudness normalization for consistent volume."
        ),
        afilter=(
            "highpass=f=100,lowpass=f=10000,afftdn=nr=18:nf=-25:tn=1,"
            "loudnorm=I=-16:TP=-1.5:LRA=11"
        ),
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
            # MKV output: copy video, all audio, and subtitles as-is; only the
            # audio codec/filter is overridden. Data/timecode tracks (e.g. the
            # 'tmcd' stream in iPhone/camera .MOV files) are intentionally NOT
            # mapped -- Matroska only supports audio/video/subtitles and would
            # fail with "Could not write header" otherwise.
            cmd += ["-map", "0:v", "-map", "0:a", "-map", "0:s?", "-c", "copy"]
        else:
            # MP4 output: keep video + audio (mp4 is picky about subtitles,
            # and data/timecode tracks are dropped here too).
            cmd += ["-map", "0:v", "-map", "0:a", "-c:v", "copy"]
    else:
        # Audio-only input (mp3/wav/m4a/...): clean the first audio stream.
        cmd += ["-map", "0:a:0"]
    cmd += list(fmt.audio_args)
    cmd += ["-af", preset.afilter]
    if has_video and fmt.mux_args:
        cmd += list(fmt.mux_args)
    cmd += ["-progress", "pipe:1", str(output_path)]
    return cmd
