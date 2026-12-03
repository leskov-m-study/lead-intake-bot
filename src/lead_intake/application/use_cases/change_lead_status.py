from collections.abc import Callable

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.ports import UnitOfWork
from lead_intake.domain.lead import Status


class ChangeLeadStatus:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def execute(self, lead_id: str, status: Status) -> LeadDTO | None:
        async with self._uow_factory() as uow:
            lead = await uow.leads.set_status(lead_id, status)
            if lead is not None:
                await uow.commit()
        return LeadDTO.from_entity(lead) if lead else None
