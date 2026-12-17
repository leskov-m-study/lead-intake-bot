from dataclasses import dataclass
from enum import StrEnum

from lead_intake.domain.attachment import Attachment
from lead_intake.domain.lead import Category


class DraftField(StrEnum):
    DESCRIPTION = "description"
    CATEGORY = "category"
    DEADLINE = "deadline"
    BUDGET = "budget"


@dataclass(frozen=True, slots=True)
class LeadDraft:
    token: str
    username: str | None
    original_text: str
    description: str
    category: Category | None
    # None awaits an answer. An empty string records an explicit skip.
    deadline: str | None
    budget: str | None
    voice_file_id: str | None = None
    transcription: str | None = None
    editing: DraftField | None = None
    attachments: tuple[Attachment, ...] = ()

    @property
    def pending(self) -> DraftField | None:
        if not self.description:
            return DraftField.DESCRIPTION
        if self.editing is not None:
            return self.editing
        if self.category is None:
            return DraftField.CATEGORY
        if self.deadline is None:
            return DraftField.DEADLINE
        if self.budget is None:
            return DraftField.BUDGET
        return None
