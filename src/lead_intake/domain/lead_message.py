from dataclasses import dataclass
from datetime import datetime

from lead_intake.domain.access import Role

MAX_MESSAGE_LENGTH = 2000


@dataclass(frozen=True, slots=True)
class LeadMessage:
    author_id: int
    author_username: str | None
    author_role: Role
    body: str
    created_at: datetime
    delivery_failed: bool | None = None
