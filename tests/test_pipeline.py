"""End-to-end pipeline tests (no HTTP): queue -> clean -> verify -> measure.

Run directly (needs ffmpeg + ffprobe on PATH):

    python3 tests/test_pipeline.py

The test media is synthetic: white noise is mixed in as the "background
noise", so we can assert that cleaning actually lowers the noise floor
while the video stream stays pixel-identical.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="anc-test-")
os.environ["ANC_STORAGE_DIR"] = str(Path(_TMP) / "storage")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db  # noqa: E402
from backend.config import FFMPEG_BIN, OUTPUTS_DIR, ensure_dirs  # noqa: E402
from backend.encoding.probe import measure_noise_floor, probe  # noqa: E402
from backend.encoding.profiles import get_format, get_preset  # noqa: E402
from backend.encoding.run_encode import run_encode  # noqa: E402
from backend.encoding.verify import stream_md5, verify_lossless  # noqa: E402


def make_noisy_video(path: Path, seconds: int = 3) -> None:
    """Test pattern video + noisy audio track (white noise = 'background')."""
    subprocess.run(
        [
            FFMPEG_BIN, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=duration={seconds}:size=640x360:rate=25",
            "-f", "lavfi", "-i", f"anoisesrc=duration={seconds}:colour=white:amplitude=0.1",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def make_noisy_audio(path: Path, seconds: int = 3) -> None:
    """Audio-only WAV of low-level white noise."""
    subprocess.run(
        [
            FFMPEG_BIN, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"anoisesrc=duration={seconds}:colour=white:amplitude=0.1",
            "-c:a", "pcm_s16le",
            str(path),
        ],
        check=True,
    )


def test_db_queue_roundtrip() -> None:
    ensure_dirs()
    db.init_db()
    job = db.create_job(
        profile="standard",
        original_filename="test.mov",
        input_path="/tmp/x",
        input_size=123,
        verify=True,
        audio_format="flac",
    )
    assert job["status"] == "queued"
    assert job["audio_format"] == "flac"

    claimed = db.claim_next_job()
    assert claimed is not None and claimed["id"] == job["id"]
    assert claimed["status"] == "processing"
    assert db.claim_next_job() is None  # nothing else queued

    db.update_job(job["id"], status="done", progress=100.0)
    assert db.get_job(job["id"])["status"] == "done"


def test_clean_video_keeps_video_pixel_identical() -> None:
    ensure_dirs()
    src = Path(_TMP) / "noisy.mp4"
    if not src.exists():
        make_noisy_video(src)

    info = probe(src)
    assert info["has_video"] is True and info["has_audio"] is True

    before = measure_noise_floor(src)
    assert before is not None

    out = OUTPUTS_DIR / "cleaned.mkv"
    seen: list[float] = []
    run_encode(src, out, get_preset("standard"), get_format("flac"), info,
               on_progress=seen.append)

    assert out.exists() and out.stat().st_size > 0
    assert seen, "no progress callbacks received"

    # THE core promise: the video stream is bit-copied -> the compressed
    # video bitstream must be byte-identical to the source's.
    assert verify_lossless(src, out), "video changed during audio cleaning!"
    # And decoding both must also give pixel-identical frames (same-codec,
    # synthetic file without edit-list quirks, so this is safe to assert).
    assert stream_md5(src, decode=True) == stream_md5(out, decode=True)

    after = measure_noise_floor(out)
    assert after is not None
    assert after < before - 3, (
        f"noise floor did not drop enough: before={before} dB, after={after} dB"
    )
    print(f"[video] noise floor {before:.1f} dB -> {after:.1f} dB ", end="")


def test_clean_audio_only_file() -> None:
    ensure_dirs()
    src = Path(_TMP) / "noisy.wav"
    make_noisy_audio(src)

    info = probe(src)
    assert info["has_video"] is False and info["has_audio"] is True

    before = measure_noise_floor(src)
    assert before is not None

    out = OUTPUTS_DIR / "cleaned.flac"
    run_encode(src, out, get_preset("standard"), get_format("flac"), info)

    assert out.exists() and out.stat().st_size > 0
    after = measure_noise_floor(out)
    assert after is not None
    assert after < before - 3, (
        f"noise floor did not drop enough: before={before} dB, after={after} dB"
    )
    # Sanity: the cleaned file still has a decodable audio stream.
    assert stream_md5(out, stream="a:0")
    print(f"[audio] noise floor {before:.1f} dB -> {after:.1f} dB ", end="")


if __name__ == "__main__":
    for fn in (
        test_db_queue_roundtrip,
        test_clean_video_keeps_video_pixel_identical,
        test_clean_audio_only_file,
    ):
        print(f"-- {fn.__name__} ... ", end="", flush=True)
        fn()
        print("OK")
    print("All tests passed.")
