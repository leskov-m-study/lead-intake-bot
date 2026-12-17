import logging

from aiogram import Bot, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ForceReply, Message
from aiohttp import ClientError

from lead_intake.application.storage_errors import LeadSaveError
from lead_intake.application.use_cases.reply_to_lead import ReplyToLead
from lead_intake.domain.lead_message import MAX_MESSAGE_LENGTH

LOGGER = logging.getLogger(__name__)
CHAT_PREFIX = "Сообщение по заявке №"


async def send_lead_message(
    bot: Bot, user_id: int, lead_id: str, text: str
) -> int | None:
    try:
        sent = await bot.send_message(
            user_id,
            f"{CHAT_PREFIX}{lead_id[:8]}\n\n{text}",
            reply_markup=ForceReply(input_field_placeholder="Ответ менеджеру"),
            request_timeout=8,
        )
    except (ClientError, OSError, TelegramAPIError, TimeoutError) as error:
        LOGGER.warning("Could not deliver lead chat message (%s)", type(error).__name__)
        return None
    return sent.message_id


def is_lead_message_reply(message: Message) -> bool:
    original = message.reply_to_message
    return bool(
        message.chat.type == ChatType.PRIVATE
        and message.from_user
        and original
        and original.from_user
        and original.from_user.id == message.bot.id
        and original.text
        and original.text.startswith(CHAT_PREFIX)
    )


def lead_chat_router(reply_to_lead: ReplyToLead) -> Router:
    router = Router()

    @router.message(is_lead_message_reply)
    async def reply(message: Message) -> None:
        text = (message.text or "").strip()
        if not text or len(text) > MAX_MESSAGE_LENGTH or "\x00" in text:
            await message.answer(
                f"Отправьте текст от 1 до {MAX_MESSAGE_LENGTH} символов."
            )
            return
        assert message.from_user is not None and message.reply_to_message is not None
        try:
            lead_id = await reply_to_lead.execute(
                message.from_user.id,
                message.reply_to_message.message_id,
                message.message_id,
                text,
            )
        except LeadSaveError:
            LOGGER.exception("Could not save lead chat reply")
            await message.answer("Не удалось сохранить ответ. Попробуйте ещё раз.")
            return
        if lead_id is None:
            await message.answer(
                "Не удалось связать ответ с заявкой. "
                "Ответьте ещё раз на сообщение менеджера."
            )
            return
        await message.answer(f"Ответ по заявке №{lead_id[:8]} передан менеджеру.")

    return router
