from typing import Protocol
from uuid import UUID

from lead_intake.domain.access import Role
from lead_intake.domain.attachment import Attachment, AttachmentUpload
from lead_intake.domain.lead import Category, Lead, Status
from lead_intake.domain.lead_draft import LeadDraft


class LeadRepository(Protocol):
    async def add(self, lead: Lead) -> None: ...
    async def get(
        self, lead_id: str, *, for_update: bool = False
    ) -> Lead | None: ...
    async def list(
        self, status: Status | None = None, *, telegram_user_id: int | None = None
    ) -> list[Lead]: ...
    async def update_details(
        self,
        lead_id: str,
        category: Category,
        status: Status,
        previous_category: Category,
        previous_status: Status,
        *,
        required_assignee_id: int | None = None,
    ) -> Lead | None: ...
    async def set_status(
        self, lead_id: str, status: Status
    ) -> tuple[Lead, Status] | None: ...


class LeadStatusNotifier(Protocol):
    async def notify(self, lead: Lead) -> None: ...


class UserRepository(Protocol):
    async def register(
        self,
        telegram_user_id: int,
        username: str | None,
        display_name: str | None = None,
    ) -> None: ...


class DraftRepository(Protocol):
    async def get(
        self, chat_id: int, user_id: int, *, for_update: bool = False
    ) -> LeadDraft | None: ...
    async def save(
        self, chat_id: int, user_id: int, draft: LeadDraft, previous_token: str | None
    ) -> bool: ...
    async def delete(self, chat_id: int, user_id: int, token: str) -> bool: ...


class DraftAttachmentRepository(Protocol):
    async def list_draft(
        self, chat_id: int, user_id: int
    ) -> tuple[Attachment, ...]: ...
    async def add(
        self, chat_id: int, user_id: int, upload: AttachmentUpload
    ) -> None: ...
    async def remove(self, chat_id: int, user_id: int, attachment_id: UUID) -> None: ...
    async def confirm(self, chat_id: int, user_id: int, lead_id: str) -> None: ...


class LeadMessageRepository(Protocol):
    async def add(
        self, lead_id: str, author_id: int, role: Role, text: str, request_id: UUID
    ) -> int | None: ...
    async def find_telegram_lead(
        self, user_id: int, reply_to_id: int
    ) -> str | None: ...


class UnitOfWork(Protocol):
    leads: LeadRepository
    users: UserRepository
    drafts: DraftRepository
    attachments: DraftAttachmentRepository
    lead_messages: LeadMessageRepository

    async def __aenter__(self) -> "UnitOfWork": ...
    async def __aexit__(self, exc_type, exc, traceback) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


class Classifier(Protocol):
    async def classify(self, text: str) -> Category | None: ...


class Transcriber(Protocol):
    async def transcribe(self, file_id: str) -> str: ...
