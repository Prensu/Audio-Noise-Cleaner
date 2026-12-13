# Audio Noise Cleaner

Audio Noise Cleaner is a self-hosted web app for removing background noise from the audio in videos or audio files. The video stream is copied without re-encoding, so the visual quality stays unchanged while only the audio is processed.

The project is designed to be run locally or on your own server. It includes a web UI, resumable uploads, background processing, and a simple API for managing jobs.

## What it does

- Removes steady background noise from audio using FFmpeg denoising filters
- Keeps the video stream untouched with `-c:v copy`
- Supports video and audio-only files
- Uses chunked, resumable uploads for large files
- Shows job progress through Server-Sent Events
- Verifies the processed video stream after each job

## Features

- FastAPI backend with a separate FFmpeg worker
- PostgreSQL support in Docker and SQLite support for local runs
- Nginx front door for the Docker setup
- Multiple audio reduction presets
- Output options for lossless and compressed audio

## Quick Start

### Docker

This is the easiest way to run the project.

```bash
docker compose up --build
```

Open [http://localhost:8081](http://localhost:8081) in your browser.

The Docker setup exposes:

- Nginx on `:8081`
- API on `:8001`

If you want to change the ports, update the `ports:` section in `docker-compose.yml`.

To run multiple workers:

```bash
docker compose up --scale worker=3
```

To stop everything and remove the database volume:

```bash
docker compose down -v
```

### Local Development

You need Python 3.10 or newer, [uv](https://docs.astral.sh/uv/), and FFmpeg.

On Ubuntu/Debian:

```bash
sudo apt install ffmpeg
```

Then start the app:

```bash
uv sync

# Terminal 1: API + web UI
uv run uvicorn backend.main:app --port 8000

# Terminal 2: worker
uv run python -m backend.worker
```

Open [http://localhost:8000](http://localhost:8000). Local mode uses SQLite, so no database setup is required.

## Noise Reduction Presets

| Preset | Processing | Best for |
| --- | --- | --- |
| `light` | 8 dB FFT reduction | Light hiss |
| `standard` | 60 Hz high-pass, 12 dB FFT reduction | Camera recordings |
| `strong` | 80 Hz–12 kHz band-pass, 20 dB FFT reduction | Loud, steady noise |
| `voice` | 100 Hz–10 kHz band-pass, 18 dB FFT reduction and loudness normalization | Speech |

The numbers are filter settings. Actual reduction varies. The cleaner estimates
each track's noise floor from its quietest RMS window, limits the value for the
selected preset and uses it to configure FFmpeg’s `afftdn`. If a usable
measurement is unavailable it enables adaptive tracking. The filter delay is
compensated per track, including the last samples of the recording.

The displayed change compares estimated noise floors on the first audio track.
A quiet pause, wind gusts or continuous speech can make this a poor guide to
perceived improvement. Listen to a representative section before sharing.

## Output Formats

| Format | Video output | Audio output | Notes                                                 |
| ------ | ------------ | ------------ | ----------------------------------------------------- |
| `flac` | `.mkv`       | `.flac`      | Lossless audio, recommended when quality matters most |
| `aac`  | `.mp4`       | `.m4a`       | Smaller files, good compatibility                     |

## How Video Preservation Works

The video stream is copied directly instead of being re-encoded. That means the original video quality is preserved while only the audio is changed.

After each job, the worker verifies that the processed video stream still matches the source video stream. The UI shows a verification status when the check passes.

### GoPro recordings

The cleaner preserves the recording timestamp when available and copies
GoPro `gpmd` telemetry into MP4. MKV stores it in a data-only MP4 attachment
named `gopro-telemetry.mp4`. The attachment keeps timed samples for extraction.
Players expecting a native telemetry track may ignore it. Other camera data
tracks, including timecode, are outside this mapping.

**Check before sharing.** Telemetry can include GPS coordinates. Keep the
original camera file for editing and workflows that need proprietary metadata.

To extract telemetry from a cleaned MKV into a new file, run

```bash
ffmpeg -n -dump_attachment:t:0 gopro-telemetry.mp4 -i cleaned.mkv \
  -map 0:v:0 -c copy -frames:v 0 -f null -
ffprobe -v error -select_streams d -show_streams gopro-telemetry.mp4
```

## Architecture

```
browser -> nginx -> FastAPI API -> jobs table
                    -> storage
                    -> worker -> ffmpeg -> verification + noise analysis
```

- The API handles uploads, job creation, and status checks.
- The worker handles audio cleaning and output generation.
- Multiple workers can run safely at the same time.
- Old files are removed automatically based on `ANC_CLEANUP_MAX_AGE_HOURS`.

## API Endpoints

| Endpoint                           | Purpose                          |
| ---------------------------------- | -------------------------------- |
| `POST /api/uploads`                | Start a resumable upload         |
| `PATCH /api/uploads/{id}?offset=N` | Upload the next chunk            |
| `GET /api/uploads/{id}`            | Check the current upload offset  |
| `POST /api/jobs`                   | Create a cleaning job            |
| `GET /api/jobs/{id}`               | Check job status and progress    |
| `GET /api/jobs/{id}/events`        | Stream live job progress via SSE |
| `GET /api/jobs/{id}/download`      | Download the cleaned file        |
| `GET /api/presets`                 | List available presets           |
| `GET /api/jobs`                    | View job history                 |
| `GET /api/health`                  | Health check                     |

Interactive API docs are available at `/docs`.

## Configuration

All configuration is optional. See `.env.example` for the full list.

| Variable                    | Default     | Description                                      |
| --------------------------- | ----------- | ------------------------------------------------ |
| `ANC_STORAGE_DIR`           | `./storage` | Directory for uploads, outputs, and SQLite files |
| `DATABASE_URL`              | unset       | PostgreSQL connection string used in Docker      |
| `ANC_VERIFY_VIDEO`          | `1`         | Enables post-job video verification              |
| `ANC_CLEANUP_MAX_AGE_HOURS` | `24`        | Removes old files after this many hours          |
| `ANC_WORKER_POLL_SECONDS`   | `2`         | Worker queue polling interval                    |
| `ANC_FFMPEG_BIN`            | `ffmpeg`    | FFmpeg binary path                               |
| `ANC_FFPROBE_BIN`           | `ffprobe`   | FFprobe binary path                              |

## Tests

Run the pipeline test with:

```bash
uv run python tests/test_pipeline.py
```

### Synthetic GoPro tests

Use Python 3.10+ and FFmpeg/ffprobe with libx264, 8/10-bit libx265, AAC and FLAC.
Check the version if you are verifying FFmpeg 8. On Ubuntu, install missing
tools with `sudo apt install ffmpeg python3-venv`. From the project root run

```bash
ffmpeg -version | head -1
ffprobe -version | head -1
python3 -m venv .venv
.venv/bin/python -m pip install 'pytest>=8'
unset DATABASE_URL ANC_DATABASE_URL  # Keep the queue test on temporary SQLite
.venv/bin/python -m pytest -q -rsx
ANC_GOPRO_FULL=1 .venv/bin/python -m pytest -q -rsx -s
```

For a separate FFmpeg installation, set `ANC_FFMPEG_BIN` and `ANC_FFPROBE_BIN`
to the absolute executable paths before running pytest. The default run uses
640×360 proxies. Full mode requires the encoders and uses these native sizes.

| Camera | Dimensions | Frame rate | HEVC pixel format |
| --- | --- | --- | --- |
| HERO9 Black | 5120×2880 | 30000/1001 | 8-bit 4:2:0 |
| HERO10 Black | 3840×2160 | 120000/1001 | 8-bit 4:2:0 |
| HERO13 Black | 5312×2988 | 60000/1001 | 10-bit 4:2:0 |

The two-second MP4s have stereo 48 kHz AAC, seeded noise, two flashes with
tones and two synthetic `gpmd` packets. The standard preset runs on both AAC/MP4
and FLAC/MKV. Tests check compressed video hashes, frame times, decoded flash
positions, audio timing, noise between tones, color tags and container metadata.
Generation uses three x265 frame threads. Run serially on a 16 GB laptop.
No GPU or camera files are required.

The suite checks for less than 2 ms of added delay, over 3 dB of steady
noise reduction at two input levels and matching telemetry packet hashes and
timestamps, including after extraction from MKV. Separate tests check the
end of the recording at 44.1 and 48 kHz across all presets. Use actual
camera files to assess wind noise, long recordings and editor compatibility.

## Troubleshooting

| Symptom                             | Fix                                                           |
| ----------------------------------- | ------------------------------------------------------------- |
| `FileNotFoundError: 'ffprobe'`      | Install FFmpeg or set `ANC_FFPROBE_BIN`                       |
| Job stays on waiting state          | Make sure the worker is running                               |
| `413 Request Entity Too Large`      | Increase `client_max_body_size` in your proxy configuration   |
| No audio stream found               | The input file has no audio track                             |
| Output file is larger than expected | This is normal when using lossless audio formats such as FLAC |

## Project Structure

- `backend/` contains the API, worker, and encoding logic
- `frontend/` contains the web UI
- `nginx/` contains the reverse-proxy configuration
- `tests/` contains the pipeline test
