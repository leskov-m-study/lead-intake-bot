from io import BytesIO
from pathlib import PurePosixPath
from unicodedata import category
from uuid import uuid4

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message
from aiohttp import ClientError

from lead_intake.domain.attachment import (
    MAX_ATTACHMENT_BYTES,
    Attachment,
    AttachmentUpload,
)

SUPPORTED_FORMATS = "JPEG, PNG, WebP, MP4, MOV или WebM"


class AttachmentRejected(ValueError):
    pass


class AttachmentTooLarge(AttachmentRejected):
    def __init__(self) -> None:
        super().__init__("Файл слишком большой. Максимум — 20 МБ.")


class BoundedFile(BytesIO):
    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > MAX_ATTACHMENT_BYTES:
            raise AttachmentTooLarge()
        return super().write(data)


def detect_format(content: bytes) -> tuple[str, str]:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if content.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in content[:1024]:
        return "video/webm", ".webm"
    if content[4:8] == b"ftyp":
        brand = content[8:12]
        if brand == b"qt  ":
            return "video/quicktime", ".mov"
        if brand in {
            b"isom",
            b"iso2",
            b"iso5",
            b"iso6",
            b"mp41",
            b"mp42",
            b"avc1",
            b"dash",
            b"M4V ",
            b"MSNV",
            b"hvc1",
        }:
            return "video/mp4", ".mp4"
    raise AttachmentRejected(
        f"Формат файла не поддерживается. Подойдут {SUPPORTED_FORMATS}."
    )


async def download_attachment(message: Message) -> AttachmentUpload:
    if message.photo:
        media = message.photo[-1]
        name = None
    else:
        media = message.video or message.document
        assert media is not None
        name = media.file_name
    if media.file_size and media.file_size > MAX_ATTACHMENT_BYTES:
        raise AttachmentTooLarge()
    with BoundedFile() as output:
        try:
            await message.bot.download(media.file_id, destination=output, timeout=45)
        except (ClientError, OSError, TelegramAPIError, TimeoutError) as error:
            if "file is too big" in str(error).lower():
                raise AttachmentTooLarge() from None
            raise AttachmentRejected("Не удалось скачать файл из Telegram.") from None
        content = output.getvalue()
    if not content or (media.file_size and len(content) != media.file_size):
        raise AttachmentRejected("Не удалось скачать файл целиком.")

    media_type, extension = detect_format(content)
    label = "Скриншот" if media_type.startswith("image/") else "Видео"
    stem = PurePosixPath((name or "").replace("\\", "/")).stem
    clean_name = "".join(char for char in stem if category(char) not in {"Cc", "Cf"})
    filename = (
        clean_name.strip(" .")[:96] or f"{label} {message.message_id}"
    ) + extension
    attachment = Attachment(uuid4(), filename, media_type, len(content))
    return AttachmentUpload(attachment, content)
