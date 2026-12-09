import asyncio

from aiogram import Bot

from lead_intake.adapters.telegram.bot import create_dispatcher
from lead_intake.adapters.transcription.gigaam import TelegramGigaAMTranscriber
from lead_intake.bootstrap import build_application
from lead_intake.config import Settings


async def run() -> None:
    settings = Settings.from_environment()
    bot = Bot(settings.telegram_bot_token)
    transcriber = TelegramGigaAMTranscriber(bot)
    application = await build_application(settings, transcriber)
    dispatcher = create_dispatcher(
        admins=settings.admin_ids,
        receive_lead=application.receive_lead,
        list_leads=application.list_leads,
        change_lead_status=application.change_lead_status,
        register_user=application.register_user,
    )
    await dispatcher.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(run())
