from collections.abc import Callable

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.ports import UnitOfWork
from lead_intake.domain.lead import Status


class ListLeads:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, status: Status | None = None, *, telegram_user_id: int | None = None
    ) -> list[LeadDTO]:
        async with self._uow_factory() as uow:
            leads = await uow.leads.list(status, telegram_user_id=telegram_user_id)
        return [LeadDTO.from_entity(lead) for lead in leads]
