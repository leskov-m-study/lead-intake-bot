from typing import Protocol

from lead_intake.domain.lead import Category, Lead, Status


class LeadRepository(Protocol):
    async def add(self, lead: Lead) -> None: ...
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
    ) -> Lead | None: ...
    async def set_status(self, lead_id: str, status: Status) -> Lead | None: ...


class UserRepository(Protocol):
    async def register(self, telegram_user_id: int, username: str | None) -> None: ...


class UnitOfWork(Protocol):
    leads: LeadRepository
    users: UserRepository

    async def __aenter__(self) -> "UnitOfWork": ...
    async def __aexit__(self, exc_type, exc, traceback) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


class Classifier(Protocol):
    async def classify(self, text: str) -> Category | None: ...


class Transcriber(Protocol):
    async def transcribe(self, file_id: str) -> str: ...
