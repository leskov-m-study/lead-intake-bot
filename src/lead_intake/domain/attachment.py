from dataclasses import dataclass
from uuid import UUID

MAX_ATTACHMENT_BYTES = 20_000_000
MAX_ATTACHMENTS = 5


@dataclass(frozen=True, slots=True)
class Attachment:
    id: UUID
    name: str
    media_type: str
    size: int


@dataclass(frozen=True, slots=True)
class AttachmentUpload:
    attachment: Attachment
    content: bytes
