import asyncio
import tempfile
import threading
from pathlib import Path

from aiogram import Bot

from lead_intake.application.transcription_errors import (
    SpeechRecognitionRejected,
    SpeechRecognitionUnavailable,
)


class TelegramGigaAMTranscriber:
    """Downloads Telegram voice files and transcribes them with local GigaAM."""

    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._service = None
        self._inference_lock = threading.Lock()

    async def transcribe(self, file_id: str) -> str:
        with tempfile.TemporaryDirectory(prefix="lead-intake-voice-") as directory:
            path = Path(directory) / "voice.ogg"
            try:
                await self._bot.download(file_id, destination=path, timeout=60)
                result = await asyncio.to_thread(self._transcribe_path, path)
            except SpeechRecognitionRejected:
                raise
            except Exception as error:
                raise SpeechRecognitionUnavailable(
                    "Local speech recognition failed"
                ) from error

        if result.status != "ok" or not result.text.strip():
            raise SpeechRecognitionRejected(result.reason or "no_speech")
        return result.text.strip()

    def _transcribe_path(self, path: Path):
        from lead_intake.adapters.transcription.local_asr.audio_io import (
            AudioDecodeError,
            AudioTooLongError,
            UnsupportedAudioError,
        )

        with self._inference_lock:
            if self._service is None:
                from lead_intake.adapters.transcription.local_asr.stt_service import (
                    STTService,
                )

                self._service = STTService()
            try:
                return self._service.transcribe(path)
            except AudioTooLongError as error:
                raise SpeechRecognitionRejected("too_long") from error
            except (AudioDecodeError, UnsupportedAudioError) as error:
                raise SpeechRecognitionRejected("unreadable_audio") from error
