from collections.abc import Callable

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.ports import LeadStatusNotifier, UnitOfWork
from lead_intake.domain.lead import Status


class ChangeLeadStatus:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        notifier: LeadStatusNotifier | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._notifier = notifier

    async def execute(self, lead_id: str, status: Status) -> LeadDTO | None:
        async with self._uow_factory() as uow:
            updated = await uow.leads.set_status(lead_id, status)
            if updated is None:
                return None
            lead, previous_status = updated
            await uow.commit()
        if self._notifier is not None and lead.status != previous_status:
            await self._notifier.notify(lead)
        return LeadDTO.from_entity(lead)
