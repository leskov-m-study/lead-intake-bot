import asyncio
import logging
from urllib.parse import urljoin

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import MenuButtonWebApp, WebAppInfo

from lead_intake.adapters.telegram.bot import create_dispatcher
from lead_intake.adapters.telegram.status_notifications import (
    TelegramLeadStatusNotifier,
)
from lead_intake.adapters.telegram_mini_app import MINI_APP_PATH
from lead_intake.adapters.transcription.gigaam import TelegramGigaAMTranscriber
from lead_intake.bootstrap import build_application
from lead_intake.config import Settings

LOGGER = logging.getLogger(__name__)


async def run() -> None:
    settings = Settings.from_environment()
    bot = Bot(settings.telegram_bot_token)
    transcriber = TelegramGigaAMTranscriber(bot)
    application = await build_application(
        settings, transcriber, TelegramLeadStatusNotifier(bot)
    )
    dispatcher = create_dispatcher(
        admins=settings.admin_ids,
        receive_lead=application.receive_lead,
        list_leads=application.list_leads,
        change_lead_status=application.change_lead_status,
        register_user=application.register_user,
        reply_to_lead=application.reply_to_lead,
    )
    if settings.web_telegram_redirect_uri:
        url = urljoin(settings.web_telegram_redirect_uri, MINI_APP_PATH)
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Открыть заявки", web_app=WebAppInfo(url=url)
                ),
                request_timeout=10,
            )
        except TelegramAPIError as error:
            LOGGER.warning(
                "Could not configure the Mini App menu: %s", type(error).__name__
            )
    await dispatcher.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(run())
