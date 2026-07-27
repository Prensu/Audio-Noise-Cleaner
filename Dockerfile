# Single image used by both the `api` and `worker` services in docker-compose.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# FFV1 is built into standard FFmpeg -- no custom compile needed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

# Install dependencies first for better layer caching.
COPY pyproject.toml ./
RUN uv sync --no-dev

COPY backend ./backend
COPY frontend ./frontend
COPY tests ./tests

EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
