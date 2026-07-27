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

| Preset     | Filter chain                                             | Best for                             |
| ---------- | -------------------------------------------------------- | ------------------------------------ |
| `light`    | `afftdn=nr=8:nf=-30:tn=1`                                | Light hiss and mild background noise |
| `standard` | `highpass=f=60,afftdn=nr=12:nf=-25:tn=1`                 | Typical phone or camera recordings   |
| `strong`   | `highpass=f=80,lowpass=f=12000,afftdn=nr=20:nf=-22:tn=1` | Strong constant noise                |
| `voice`    | speech band-pass + `afftdn` + `loudnorm`                 | Speech, podcasts, and talking videos |

`afftdn` is FFmpeg's FFT-based denoiser. It works best for steady noise such as hum, fan noise, or air-conditioner noise. It is not meant to remove sudden sounds like door slams or voices in the background.

## Output Formats

| Format | Video output | Audio output | Notes                                                 |
| ------ | ------------ | ------------ | ----------------------------------------------------- |
| `flac` | `.mkv`       | `.flac`      | Lossless audio, recommended when quality matters most |
| `aac`  | `.mp4`       | `.m4a`       | Smaller files, good compatibility                     |

## How Video Preservation Works

The video stream is copied directly instead of being re-encoded. That means the original video quality is preserved while only the audio is changed.

After each job, the worker verifies that the processed video stream still matches the source video stream. The UI shows a verification status when the check passes.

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
