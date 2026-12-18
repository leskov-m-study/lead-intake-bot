import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiohttp import ClientError

from lead_intake.domain.lead import Lead, Status

LOGGER = logging.getLogger(__name__)
NOTIFIED_STATUSES = {
    Status.IN_PROGRESS: "В работе",
    Status.DONE: "Готово",
    Status.REJECTED: "Отклонена",
}


class TelegramLeadStatusNotifier:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def notify(self, lead: Lead) -> None:
        status = NOTIFIED_STATUSES.get(lead.status)
        if status is None:
            return
        try:
            await self._bot.send_message(
                lead.telegram_user_id,
                f"Заявка №{lead.id[:8]}. Новый статус: «{status}».",
                request_timeout=5,
            )
        except (ClientError, OSError, TelegramAPIError, TimeoutError) as error:
            LOGGER.warning(
                "Could not notify client about lead status (%s)", type(error).__name__
            )
