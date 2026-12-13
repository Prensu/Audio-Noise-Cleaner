"""Exercise astats parsing without depending on the installed FFmpeg version."""
import subprocess
from unittest.mock import patch

import pytest


@pytest.mark.parametrize(
    "stderr, returncode, expected",
    [
        ("RMS trough dB: -40.25", 0, -40.25),
        ("RMS through dB: -41.75", 0, -41.75),
        ("RMS trough dB: -inf\nRMS through dB: nan\nRMS trough dB: +inf", 0, None),
        ("RMS trough dB: -32\nRMS through dB: -44\nRMS trough dB: nan", 0, -44),
        ("RMS through dB: -45\nRMS through dB: -inf", 0, -45),
        ("RMS trough dB: -37\nRMS trough dB: inf", 0, -37),
        ("RMS peak dB: -6\nRMS trough dB: invalid", 0, None),
        ("RMS through dB: -48", 1, None),
    ],
    ids=["trough", "through", "no-finite", "last-finite", "neg-inf", "pos-inf",
         "bad-value", "ffmpeg-failed"],
)
def test_measure_noise_floor(stderr, returncode, expected):
    from backend.encoding.probe import measure_noise_floor

    log = "\n".join(f"[Parsed_astats_0 @ 0x123] {line}" for line in stderr.splitlines())
    result = subprocess.CompletedProcess(["ffmpeg"], returncode, stderr=log)
    with patch("backend.encoding.probe.subprocess.run", return_value=result):
        assert measure_noise_floor("GX010001.MP4") == expected
