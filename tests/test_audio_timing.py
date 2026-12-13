"""Check latency compensation independently of GoPro fixtures or libx265."""
import subprocess
import sys
from array import array

import pytest


@pytest.mark.parametrize("rate", [44100, 48000])
@pytest.mark.parametrize("preset", ["light", "standard", "strong", "voice"])
def test_tone_alignment_and_tail(rate, preset):
    from backend.config import FFMPEG_BIN
    from backend.encoding.profiles import get_preset

    # The second tone fits entirely within the filter's final 25 ms.
    signal = ("aevalsrc='0.5*sin(2*PI*1000*t)*"
              f"(between(t,0.5,0.6)+between(t,1.98,2))':s={rate}:d=2")
    pcm = subprocess.check_output([
        FFMPEG_BIN, "-nostdin", "-v", "error", "-f", "lavfi", "-i", signal,
        "-af", get_preset(preset).audio_filter(rate, -40),
        "-ar", str(rate), "-f", "s16le", "-",
    ], timeout=30)
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    assert len(samples) == 2 * rate
    peak = max(samples)
    assert peak > 1000
    start = next(i for i, sample in enumerate(samples) if sample > 0.45 * peak)
    assert abs(start - rate // 2) < rate * 0.001
    assert max(samples[-100:]) > 0.45 * peak


@pytest.mark.parametrize("reading", [None, float("nan"), float("inf"), -100])
def test_unusable_floor_uses_tracking(reading):
    from backend.encoding.profiles import get_preset

    assert "afftdn=nr=12:nf=-25:tn=1" in get_preset("standard").audio_filter(48000, reading)
