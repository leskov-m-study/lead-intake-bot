from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4


class Category(StrEnum):
    DESIGN = "design"
    WEBSITE = "website"
    ONLINE_STORE = "online_store"
    CRM = "crm"
    SEO = "seo"
    LANDING_PAGE = "landing_page"
    OTHER = "other"
    UNKNOWN = "unknown"


class Status(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    REJECTED = "rejected"


class MessageKind(StrEnum):
    TEXT = "text"
    VOICE = "voice"


@dataclass(frozen=True, slots=True)
class Lead:
    id: str
    telegram_user_id: int
    username: str | None
    original_text: str
    message_kind: MessageKind
    category: Category
    status: Status
    created_at: datetime
    voice_file_id: str | None = None
    transcription: str | None = None
    description: str | None = None
    deadline: str | None = None
    budget: str | None = None
    assignee_id: int | None = None
    assignee_name: str | None = None

    @classmethod
    def receive(
        cls,
        telegram_user_id: int,
        username: str | None,
        original_text: str,
        message_kind: MessageKind,
        category: Category,
        voice_file_id: str | None = None,
        transcription: str | None = None,
        *,
        description: str | None = None,
        deadline: str | None = None,
        budget: str | None = None,
        lead_id: str | None = None,
    ) -> "Lead":
        return cls(
            id=lead_id or str(uuid4()),
            telegram_user_id=telegram_user_id,
            username=username,
            original_text=original_text,
            message_kind=message_kind,
            category=category,
            status=Status.NEW,
            created_at=datetime.now(UTC),
            voice_file_id=voice_file_id,
            transcription=transcription,
            description=description,
            deadline=deadline,
            budget=budget,
        )
