from collections.abc import Callable
from uuid import NAMESPACE_URL, uuid5

from lead_intake.application.ports import UnitOfWork
from lead_intake.application.storage_errors import LeadSaveError
from lead_intake.domain.access import Role


class ReplyToLead:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, user_id: int, reply_to_id: int, message_id: int, text: str
    ) -> str | None:
        request_id = uuid5(NAMESPACE_URL, f"telegram-lead-reply:{user_id}:{message_id}")
        try:
            async with self._uow_factory() as uow:
                lead_id = await uow.lead_messages.find_telegram_lead(
                    user_id, reply_to_id
                )
                if lead_id is None:
                    return None
                await uow.lead_messages.add(
                    lead_id, user_id, Role.GUEST, text, request_id
                )
                await uow.commit()
        except Exception as error:
            raise LeadSaveError("Could not save Telegram chat reply") from error
        return lead_id
