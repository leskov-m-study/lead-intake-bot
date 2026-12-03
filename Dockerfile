FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_DEV=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.11.4 /uv /uvx /bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock README.md ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra asr --no-install-project

COPY src ./src

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra asr --no-editable

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data /home/app/.cache/huggingface /home/app/.cache/torch \
    && chown -R app:app /data /home/app/.cache

ENV PATH="/app/.venv/bin:$PATH" \
    DATABASE_PATH=/data/leads.sqlite3 \
    HF_HOME=/home/app/.cache/huggingface \
    TORCH_HOME=/home/app/.cache/torch

USER app

CMD ["python", "-m", "lead_intake.main"]
