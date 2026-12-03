# Lead Intake Bot

Single application for receiving and classifying requests through Telegram.

## Architecture

The project uses a layered Clean Architecture layout; it is deployed as one
application, not as a set of microservices.

- `domain/` contains lead entities and domain enums.
- `application/` contains use cases, input/output DTOs, and ports.
- `adapters/` contains Telegram, classification, and speech recognition
  integrations.
- `infrastructure/` contains SQLite repositories and Unit of Work.
- `bootstrap.py` is the composition root that wires implementations to ports.

Dependencies point inward: use cases depend on application ports and domain
objects, while Telegram and SQLite implement those ports. The Telegram layer
does not issue database queries directly.

## Request flow

`Telegram update -> DTO -> receive lead use case -> classifier/transcriber ->
Unit of Work/repository -> DTO -> Telegram response`

Voice leads keep the Telegram voice `file_id` alongside the transcription, so
the admin command can show the original audio and classified text. A concrete
speech recognition provider is implemented in the transcription adapter with
the local GigaAM-v3, Silero VAD, FFmpeg, and faster-whisper language detection
pipeline. Model loading is lazy and the first transcription downloads model
weights from Hugging Face.

## Configuration and run

Edit `.env` (create it from `.env.example` if it is missing), set
`TELEGRAM_BOT_TOKEN`, and set `ADMIN_IDS` to the comma-separated Telegram user
IDs allowed to use `/leads` and `/status`. The bot loads `.env` automatically.
There is no separate web dashboard yet. The current admin interface is inside
Telegram: use `/id` to see your numeric user ID, add it to `ADMIN_IDS`, and
restart the bot. Then use `/leads` and `/status ID new|in_progress|done|rejected`.

Install the ASR dependencies with `uv` and CPU PyTorch wheels, then run the bot:

```bash
uv sync --extra asr
uv run --extra asr python -m lead_intake.main
```

For a local run outside Docker, install FFmpeg (`ffmpeg` and `ffprobe`) on the
host. On the first voice message, the application downloads model weights. This
project is currently configured to use CPU PyTorch wheels.

## Docker Compose

The container installs the project with `uv`, includes FFmpeg, and stores the
SQLite database and downloaded speech models in persistent volumes. Set the
token and admin IDs in `.env`, then start the bot:

```bash
docker compose up --build -d
docker compose logs -f bot
```

Stop it with `docker compose down`. The named volumes keep requests and model
weights across container rebuilds.
