"""Short HEVC/AAC camera fixtures. Set ANC_GOPRO_FULL=1 for native dimensions."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from array import array
from pathlib import Path

import pytest

# Defer backend imports until test execution. test_pipeline configures its
# temporary storage at collection time, before backend.config may be loaded.

# Nominal rates use the 1000/1001 clock. The two flash frames therefore
# appear at 0.5005 and 1.5015 seconds, exactly on 48 kHz sample boundaries.
MODES = [
    ("HERO9", 5120, 2880, 30, "yuv420p"),
    ("HERO10", 3840, 2160, 120, "yuv420p"),
    ("HERO13", 5312, 2988, 60, "yuv420p10le"),
]
FULL = os.getenv("ANC_GOPRO_FULL") == "1"
STAMP = "2026-01-01T02:03:04.000000Z"
RATE = 48000


def ffmpeg(*args, payload=None):
    from backend.config import FFMPEG_BIN

    return subprocess.run(
        [FFMPEG_BIN, "-v", "error", "-nostdin", "-y", *args],
        input=payload, stdout=subprocess.PIPE, check=True, timeout=300,
    ).stdout


def inspect_media(path: Path):
    from backend.config import FFPROBE_BIN

    data = json.loads(subprocess.check_output([
        FFPROBE_BIN, "-v", "error", "-of", "json", "-show_entries",
        "stream=index,codec_type,codec_tag_string,profile,color_space,color_transfer,"
        "color_primaries,start_time:format_tags:packet=stream_index,pts_time,size",
        path,
    ], timeout=30))
    tracks = {s["codec_type"]: s for s in data["streams"]}
    packets = data["packets"]
    pts = sorted(float(p["pts_time"]) for p in packets
                 if p["stream_index"] == tracks["video"]["index"])
    tags = {k.lower(): v for k, v in data["format"]["tags"].items()}
    if "data" in tracks:
        track = tracks["data"]
        assert track["codec_tag_string"] == "gpmd"
        assert any(p["stream_index"] == track["index"] and int(p["size"]) > 0
                   for p in packets)
    return tracks, pts, tags


def make_camera_clip(path: Path, model, width, height, fps, pixel_format):
    # Two different GPMF DEVC packets let us detect a missing/reordered
    # sample. MPEG-TS assigns the bin_data codec needed to mux MP4 gpmd.
    metadata = path.with_suffix(".ts")
    packet = b"DEVC\x00\x01\x00\x0cDVIDL\x04\x00\x01\x00\x00\x00"
    ffmpeg("-f", "data", "-raw_packet_size", "20", "-i", "pipe:0",
           "-map", "0:d", "-c", "copy", "-bsf:d", "setts=pts=N/TB:dts=N/TB",
           metadata, payload=packet + b"\x01" + packet + b"\x02")
    flashes = f"eq(n,{fps // 2})+eq(n,{3 * fps // 2})"
    video = (f"testsrc2=size={width}x{height}:rate={fps * 1000}/1001:duration=2,"
             f"drawbox=c=white:t=fill:enable='{flashes}'")
    ffmpeg(
        "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", soundtrack(0.002),
        "-f", "mpegts", "-i", metadata, "-map", "0:v", "-map", "1:a", "-map", "2:d",
        "-c:d", "copy", "-bsf:d", "setts=pts=N/TB:dts=N/TB:duration=1/TB", "-tag:d", "gpmd",
        "-filter_threads", "2", "-c:v", "libx265", "-preset", "ultrafast", "-crf", "32",
        "-x265-params", "pools=none:frame-threads=3:log-level=error:rc-lookahead=5:"
                        "bframes=2:colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-pix_fmt", pixel_format, "-tag:v", "hvc1", "-color_primaries", "bt709",
        "-colorspace", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k",
        "-metadata", f"creation_time={STAMP}", "-metadata", f"title=GoPro {model} Black",
        "-metadata", "comment=Synthetic camera test", path,
    )


def soundtrack(amplitude):
    gate = "(between(t,0.5005,0.6005)+between(t,1.5015,1.6015))"
    return (f"anoisesrc=r={RATE}:d=2:a={amplitude}:seed=91,"
            f"aeval='val(0)+0.45*sin(2*PI*1000*t)*{gate}|"
            f"val(0)+0.4*sin(2*PI*2000*t)*{gate}':c=stereo")


@pytest.fixture(scope="session", params=MODES,
                ids=[m[0] + ("-native" if FULL else "-proxy") for m in MODES])
def camera(request, tmp_path_factory):
    from backend.config import FFMPEG_BIN

    model, width, height, fps, pixel_format = request.param
    if not FULL:
        width, height = 640, 360
    capabilities = ffmpeg("-hide_banner", "-encoders").split()
    if b"libx265" in capabilities:
        capabilities = ffmpeg("-hide_banner", "-h", "encoder=libx265").split()
    if pixel_format.encode() not in capabilities:
        reason = f"{FFMPEG_BIN} needs libx265 with {pixel_format}"
        if FULL:
            pytest.fail(reason)
        pytest.skip(reason)
    path = tmp_path_factory.mktemp("gopro") / model / "GX010001.MP4"
    path.parent.mkdir()
    make_camera_clip(path, model, width, height, fps, pixel_format)
    tracks, _, tags = inspect_media(path)
    assert tracks["video"]["codec_tag_string"] == "hvc1"
    assert "data" in tracks
    assert tags["creation_time"] == STAMP
    assert tags["title"] == f"GoPro {model} Black"
    assert tags["comment"] == "Synthetic camera test"
    return path, width, height, fps, pixel_format


@pytest.fixture(scope="module", params=["aac", "flac"])
def cleaned(camera, request):
    from backend.encoding.probe import probe
    from backend.encoding.profiles import get_format, get_preset
    from backend.encoding.run_encode import run_encode

    src, width, height, fps, pixel_format = camera
    fmt = get_format(request.param)
    out = src.with_name("clean" + fmt.video_container)
    run_encode(src, out, get_preset("standard"), fmt, probe(src))
    for path, codec in ((src, "aac"), (out, fmt.name)):
        info = probe(path)
        assert info["has_video"] and info["has_audio"]
        assert (info["audio_codec"], info["sample_rate"], info["channels"]) == (codec, "48000", 2)
        assert (info["video_codec"], info["width"], info["height"], info["pix_fmt"]) == (
            "hevc", width, height, pixel_format)
    return src, out, fps


def test_hevc_copy_and_timing(cleaned):
    from backend.encoding.verify import verify_lossless

    src, out, fps = cleaned
    assert verify_lossless(src, out)
    _, pts, _ = inspect_media(src)
    _, copied, _ = inspect_media(out)
    expected = [n * 1.001 / fps for n in range(2 * fps)]
    # MKV rounds to milliseconds and may report an approximate avg_frame_rate.
    assert pts == pytest.approx(expected, abs=0.000001)
    assert copied == pytest.approx(pts, abs=0.001)
    # Decode every frame, keeping only its mean brightness. Confirm that the
    # two flash indices used for the audio measurements really are white.
    frames = ffmpeg("-xerror", "-threads", "2", "-i", out, "-map", "0:v:0",
                    "-filter_threads", "1", "-vf", "scale=1:1:flags=area,format=gray",
                    "-fps_mode", "passthrough", "-f", "rawvideo", "-")
    assert len(frames) == len(pts)
    assert [i for i, v in enumerate(frames) if v > 230] == [fps // 2, 3 * fps // 2]


def test_metadata(cleaned):
    src, out, _ = cleaned
    tracks, _, tags = inspect_media(src)
    other, _, out_tags = inspect_media(out)
    for key in ("color_space", "color_transfer", "color_primaries"):
        assert tracks["video"][key] == other["video"][key] == "bt709"
    assert tracks["video"]["profile"] == other["video"]["profile"]
    for key in ("title", "comment"):
        assert tags[key] == out_tags[key]


def telemetry_packets(path):
    from backend.config import FFPROBE_BIN

    data = json.loads(subprocess.check_output([
        FFPROBE_BIN, "-v", "error", "-of", "json", "-select_streams", "d",
        "-show_data_hash", "sha256", "-show_entries",
        "stream=codec_tag_string:packet=pts_time,duration_time,data_hash", path,
    ], timeout=30))
    assert [s["codec_tag_string"] for s in data["streams"]] == ["gpmd"]
    return data["packets"]


def test_telemetry_bytes_and_timestamps(cleaned, tmp_path):
    src, out, _ = cleaned
    packets = telemetry_packets(src)
    assert [p["pts_time"] for p in packets] == ["0.000000", "1.000000"]
    assert len({p["data_hash"] for p in packets}) == 2
    if out.suffix == ".mkv":
        attached = tmp_path / "telemetry.mp4"
        ffmpeg("-dump_attachment:t:0", attached, "-i", out,
               "-map", "0:v:0", "-c", "copy", "-frames:v", "0", "-f", "null", "-")
        out = attached
    assert telemetry_packets(out) == packets


def test_recording_time_retained(cleaned):
    _, out, _ = cleaned
    _, _, tags = inspect_media(out)
    assert tags.get("creation_time") == STAMP


def audio_metrics(path: Path, fps: int):
    # Decode actual samples. Stream durations alone cannot reveal filter delay.
    tracks, pts, _ = inspect_media(path)
    start = float(tracks["audio"]["start_time"])
    pcm = array("h", ffmpeg("-i", path, "-map", "0:a:0", "-f", "s16le", "-"))
    if sys.byteorder != "little":
        pcm.byteswap()
    # Permit one AAC frame of padding plus 1 ms of container rounding.
    audio_end = start + len(pcm) / (2 * RATE)
    video_end = pts[-1] + 1.001 / fps
    assert abs(audio_end - video_end) <= 1024 / RATE + 0.001
    offsets = []
    levels = []
    for channel in (pcm[::2], pcm[1::2]):
        for frame in (fps // 2, 3 * fps // 2):
            flash = pts[frame]
            center = round((flash - start) * RATE)
            onset = next((i for i in range(center - 4800, center + 4800)
                          if abs(channel[i]) > 0.2 * 32768), None)
            assert onset is not None, f"lost tone near {flash}s"
            offsets.append(start + onset / RATE - flash)
        # Measure between tones, away from encoder padding and filter startup.
        quiet = channel[43200:62400]  # 0.9 to 1.3 seconds
        power = sum(x * x for x in quiet) / len(quiet)
        assert power > 0, "background was completely muted"
        levels.append(10 * math.log10(power / 32768**2))
    return offsets, levels


@pytest.fixture(scope="module")
def audio_change(cleaned):
    src, out, fps = cleaned
    before, levels_in = audio_metrics(src, fps)
    after, levels_out = audio_metrics(out, fps)
    assert max(map(abs, before)) < 0.002
    shifts = [b - a for a, b in zip(before, after)]
    drops = [a - b for a, b in zip(levels_in, levels_out)]
    print(f"\n{src.parent.name} {out.suffix} delay (ms) {[round(s * 1000, 2) for s in shifts]}, "
          f"steady noise reduction (dB) {[round(d, 2) for d in drops]}")
    return shifts, drops


def test_audio_delay_and_drift(audio_change):
    shifts, _ = audio_change
    assert max(map(abs, shifts)) < 0.002
    assert max(shifts) - min(shifts) < 0.002


def test_one_frame_sync(cleaned, audio_change):
    _, _, fps = cleaned
    shifts, _ = audio_change
    assert max(map(abs, shifts)) <= 1.001 / fps


def test_noise_reduction(cleaned, audio_change):
    from backend.encoding.probe import measure_noise_floor

    src, out, _ = cleaned
    before, after = measure_noise_floor(src), measure_noise_floor(out)
    assert before is not None and after is not None
    assert math.isfinite(before) and math.isfinite(after)
    assert before - after > 3
    _, drops = audio_change
    assert min(drops) > 3


@pytest.fixture(scope="module")
def louder_drops(cleaned):
    """Remux the same video with a louder background, avoiding another x265 encode."""
    from backend.encoding.probe import measure_noise_floor, probe
    from backend.encoding.profiles import get_format, get_preset
    from backend.encoding.run_encode import run_encode

    original, output, fps = cleaned
    src = original.with_name("louder.mp4")
    out = output.with_stem("louder_clean")
    ffmpeg("-i", original, "-f", "lavfi", "-i", soundtrack(0.06),
           "-map", "0:v", "-map", "1:a", "-map", "0:d", "-c", "copy",
           "-c:a", "aac", "-b:a", "192k", "-tag:d", "gpmd", src)
    fmt = get_format("aac" if out.suffix == ".mp4" else "flac")
    run_encode(src, out, get_preset("standard"), fmt, probe(src))
    floor_in, floor_out = measure_noise_floor(src), measure_noise_floor(out)
    assert floor_in is not None and floor_out is not None
    _, before = audio_metrics(src, fps)
    _, after = audio_metrics(out, fps)
    drops = [a - b for a, b in zip(before, after)]
    print(f"\nlouder background reduction (dB) {[round(d, 2) for d in drops]}")
    return drops, floor_in - floor_out


def test_louder_noise_estimate(louder_drops):
    drops, estimate = louder_drops
    # Catch an inflated estimate caused by the leading silent filter delay.
    assert abs(estimate - sum(drops) / len(drops)) < 2


def test_louder_noise_reduction(louder_drops):
    drops, _ = louder_drops
    assert min(drops) > 3
