"""Post-clean verification that the video stream really is untouched.

The video is stream-copied (`-c:v copy`), so the compressed video packets in
the output must be byte-identical to the input's. We prove it by hashing the
demuxed video bitstream of both files:

    ffmpeg -i file -map 0:v:0 -c copy -f md5 -

Matching hashes = the exact same video bits, just in a new container.

Why not compare decoded frames? Container quirks make that unreliable across
remuxes even when the bits are identical: iPhone/QuickTime .MOV files carry
edit lists (and Dolby Vision metadata) that change how ffmpeg trims/timestamps
the first frames when decoding MOV vs MKV, producing false mismatches.
Hashing the bitstream is both stronger (bit-identical, not merely
pixel-identical) and far faster -- nothing is decoded, so it runs at disk
speed even for multi-GB files.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from backend.config import FFMPEG_BIN


class VerifyError(RuntimeError):
    pass


def stream_md5(path: Path | str, stream: str = "v:0", *, decode: bool = False) -> str:
    """MD5 of a stream's compressed bitstream (default) or decoded data."""
    cmd = [
        FFMPEG_BIN,
        "-v", "error",
        "-nostdin",
        "-i", str(path),
        "-map", f"0:{stream}",
    ]
    if not decode:
        cmd += ["-c", "copy"]
    cmd += ["-f", "md5", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise VerifyError(
            f"ffmpeg md5 failed for {path}: {result.stderr.strip()[-1000:]}"
        )
    for line in result.stdout.splitlines():
        if line.startswith("MD5="):
            return line.split("=", 1)[1].strip()
    raise VerifyError(f"No MD5 line in ffmpeg output for {path}")


def verify_lossless(original: Path | str, encoded: Path | str) -> bool:
    """True if both files contain the byte-identical video bitstream."""
    return stream_md5(original) == stream_md5(encoded)
