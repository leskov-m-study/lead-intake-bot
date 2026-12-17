from dataclasses import dataclass
from datetime import datetime

from lead_intake.domain.lead import Category, Lead, MessageKind, Status


@dataclass(frozen=True, slots=True)
class LeadDTO:
    id: str
    telegram_user_id: int
    username: str | None
    original_text: str
    message_kind: MessageKind
    category: Category
    status: Status
    created_at: datetime
    voice_file_id: str | None
    transcription: str | None
    description: str | None = None
    deadline: str | None = None
    budget: str | None = None
    assignee_id: int | None = None
    assignee_name: str | None = None

    @classmethod
    def from_entity(cls, lead: Lead) -> "LeadDTO":
        return cls(
            id=lead.id,
            telegram_user_id=lead.telegram_user_id,
            username=lead.username,
            original_text=lead.original_text,
            message_kind=lead.message_kind,
            category=lead.category,
            status=lead.status,
            created_at=lead.created_at,
            voice_file_id=lead.voice_file_id,
            transcription=lead.transcription,
            description=lead.description,
            deadline=lead.deadline,
            budget=lead.budget,
            assignee_id=lead.assignee_id,
            assignee_name=lead.assignee_name,
        )
