import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from lead_intake.adapters.telegram.status_notifications import (
    TelegramLeadStatusNotifier,
)
from lead_intake.application.use_cases.change_lead_status import ChangeLeadStatus
from lead_intake.application.use_cases.edit_lead import EditLead
from lead_intake.domain.lead import Category, Lead, MessageKind, Status


@pytest.mark.parametrize("entry_point", ["bot", "web"])
@pytest.mark.parametrize(
    ("previous", "target", "label"),
    [
        (Status.NEW, Status.IN_PROGRESS, "В работе"),
        (Status.IN_PROGRESS, Status.DONE, "Готово"),
        (Status.IN_PROGRESS, Status.REJECTED, "Отклонена"),
        (Status.DONE, Status.DONE, None),
        (Status.IN_PROGRESS, Status.NEW, None),
    ],
)
def test_notifies_client_only_after_saving_new_status(
    entry_point, previous, target, label
):
    lead = Lead.receive(101, None, "Нужен сайт", MessageKind.TEXT, Category.WEBSITE)
    lead = replace(lead, status=target)
    uow = MagicMock(
        leads=SimpleNamespace(
            set_status=AsyncMock(return_value=(lead, previous)),
            update_details=AsyncMock(return_value=lead),
        ),
        commit=AsyncMock(),
    )
    uow.__aenter__.return_value = uow

    async def send(*args, **kwargs):
        uow.commit.assert_awaited_once()
        uow.__aexit__.assert_awaited_once()

    bot = SimpleNamespace(send_message=AsyncMock(side_effect=send))
    notifier = TelegramLeadStatusNotifier(bot)
    if entry_point == "bot":
        status = ChangeLeadStatus(lambda: uow, notifier)
        assert asyncio.run(status.execute(lead.id[:8], target)).status is target
    else:
        edit = EditLead(lambda: uow, notifier)
        assert asyncio.run(
            edit.execute(lead.id, Category.WEBSITE, target, Category.WEBSITE, previous)
        )

    if label is None:
        bot.send_message.assert_not_awaited()
    else:
        bot.send_message.assert_awaited_once_with(
            101, f"Заявка №{lead.id[:8]}. Новый статус: «{label}».", request_timeout=5
        )


def test_telegram_failure_preserves_successful_change(caplog):
    lead = Lead.receive(101, None, "Нужен сайт", MessageKind.TEXT, Category.WEBSITE)
    finished = replace(lead, status=Status.DONE)
    uow = MagicMock(
        leads=SimpleNamespace(
            set_status=AsyncMock(return_value=(finished, lead.status))
        ),
        commit=AsyncMock(),
    )
    uow.__aenter__.return_value = uow
    bot = SimpleNamespace(
        send_message=AsyncMock(side_effect=OSError("Telegram offline"))
    )
    status = ChangeLeadStatus(lambda: uow, TelegramLeadStatusNotifier(bot))
    assert asyncio.run(status.execute(lead.id, Status.DONE)).status is Status.DONE
    uow.commit.assert_awaited_once()
    assert "Could not notify client" in caplog.text
