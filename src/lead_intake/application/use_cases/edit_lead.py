from collections.abc import Callable

from lead_intake.application.ports import LeadStatusNotifier, UnitOfWork
from lead_intake.domain.lead import Category, Status


class EditLead:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        notifier: LeadStatusNotifier | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._notifier = notifier

    async def execute(
        self,
        lead_id: str,
        category: Category,
        status: Status,
        previous_category: Category,
        previous_status: Status,
        *,
        required_assignee_id: int | None = None,
    ) -> bool:
        async with self._uow_factory() as uow:
            lead = await uow.leads.update_details(
                lead_id, category, status, previous_category, previous_status,
                required_assignee_id=required_assignee_id,
            )
            if lead is None:
                return False
            await uow.commit()
        if self._notifier is not None and lead.status != previous_status:
            await self._notifier.notify(lead)
        return True
