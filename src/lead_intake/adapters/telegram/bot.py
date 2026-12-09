import logging

from aiogram import Dispatcher, F
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, ExceptionTypeFilter
from aiogram.types import ErrorEvent, Message

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.dto.receive_lead import ReceiveLeadRequest
from lead_intake.application.storage_errors import LeadSaveError, UserRegistrationError
from lead_intake.application.transcription_errors import (
    SpeechRecognitionRejected,
    SpeechRecognitionUnavailable,
)
from lead_intake.application.use_cases.change_lead_status import ChangeLeadStatus
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.application.use_cases.register_user import RegisterUser
from lead_intake.domain.lead import Category, MessageKind, Status

logger = logging.getLogger(__name__)

CATEGORY_LABELS = {
    Category.DESIGN: "дизайн",
    Category.WEBSITE: "разработка сайта",
    Category.ONLINE_STORE: "интернет-магазин",
    Category.CRM: "CRM",
    Category.SEO: "SEO-продвижение",
    Category.LANDING_PAGE: "лендинг",
    Category.OTHER: "другой запрос",
}
REQUEST_EXAMPLES = (
    "Опишите задачу: дизайн, разработка сайта или интернет-магазина, CRM, "
    "SEO-продвижение либо лендинг. Например: «Нужен лендинг для школы английского». "
    "Можно написать или отправить голосовое."
)


def create_dispatcher(
    admins: frozenset[int],
    receive_lead: ReceiveLead,
    list_leads: ListLeads,
    change_lead_status: ChangeLeadStatus,
    register_user: RegisterUser,
) -> Dispatcher:
    dispatcher = Dispatcher()

    @dispatcher.errors(
        ExceptionTypeFilter(LeadSaveError),
        F.update.message.as_("message"),
    )
    async def lead_save_failed(event: ErrorEvent, message: Message) -> None:
        logger.error("Could not save lead", exc_info=event.exception)
        await message.answer("Не удалось подтвердить приём заявки. Попробуйте позже.")

    @dispatcher.message(Command("start"))
    async def start(message: Message) -> None:
        if message.chat.type == ChatType.PRIVATE and message.from_user is not None:
            try:
                await register_user.execute(
                    message.from_user.id, message.from_user.username
                )
            except UserRegistrationError:
                logger.exception("Could not register Telegram user")
                await message.answer("Регистрация недоступна. Повторите /start позже.")
                return
        await message.answer(REQUEST_EXAMPLES)

    @dispatcher.message(Command("help"))
    async def help_command(message: Message) -> None:
        await message.answer(REQUEST_EXAMPLES)

    @dispatcher.message(Command("id"))
    async def show_id(message: Message) -> None:
        await message.answer(f"Ваш Telegram ID: {message.from_user.id}")

    @dispatcher.message(Command("leads"))
    async def leads(message: Message) -> None:
        if message.from_user.id not in admins:
            await message.answer("Команда доступна только администратору.")
            return
        if message.chat.type != ChatType.PRIVATE:
            await message.answer("Список заявок доступен в личном чате с ботом.")
            return
        items = await list_leads.execute()
        if not items:
            await message.answer("Заявок пока нет.")
            return
        for item in items[:20]:
            await message.answer(_format_lead(item))
            if item.message_kind is MessageKind.VOICE and item.voice_file_id:
                await message.answer_voice(item.voice_file_id)

    @dispatcher.message(Command("status"))
    async def status(message: Message, command: CommandObject) -> None:
        if message.from_user.id not in admins:
            await message.answer("Команда доступна только администратору.")
            return
        parts = (command.args or "").split()
        try:
            lead_id, value = parts
            lead_id = lead_id.removeprefix("#")
            if not lead_id:
                raise ValueError("Missing lead ID")
            updated = await change_lead_status.execute(lead_id, Status(value))
        except (ValueError, TypeError):
            updated = None
        await message.answer(
            "Статус обновлён."
            if updated
            else "Формат: /status ID new|in_progress|done|rejected"
        )

    @dispatcher.message(F.text)
    async def receive_text(message: Message) -> None:
        lead = await receive_lead.execute(
            ReceiveLeadRequest(
                telegram_user_id=message.from_user.id,
                username=message.from_user.username,
                text=message.text,
            )
        )
        if lead is None:
            await message.answer(REQUEST_EXAMPLES)
            return
        await message.answer(
            f"Заявка принята: {CATEGORY_LABELS[lead.category]}. Статус: new."
        )

    @dispatcher.message(F.voice)
    async def receive_voice(message: Message) -> None:
        if message.voice.duration > 300:
            await message.answer("Голосовое должно быть не длиннее 5 минут.")
            return
        if message.voice.file_size and message.voice.file_size > 20 * 1024 * 1024:
            await message.answer("Файл слишком большой. Максимальный размер — 20 МиБ.")
            return
        await message.answer("🎧 Распознаю голосовое сообщение…")
        try:
            lead = await receive_lead.execute(
                ReceiveLeadRequest(
                    telegram_user_id=message.from_user.id,
                    username=message.from_user.username,
                    voice_file_id=message.voice.file_id,
                )
            )
        except SpeechRecognitionUnavailable:
            logger.exception("Speech recognition failed")
            await message.answer(
                "Распознавание временно недоступно. Можно отправить заявку текстом."
            )
            return
        except SpeechRecognitionRejected as error:
            answers = {
                "unreadable_audio": (
                    "Не удалось прочитать аудио. Запишите голосовое заново."
                ),
                "too_long": "Голосовое должно быть не длиннее 5 минут.",
                "no_speech": "Не удалось найти речь в голосовом сообщении.",
                "speech_too_short": (
                    "Запись слишком короткая. Попробуйте записать фразу длиннее."
                ),
                "unsupported_language": (
                    "Пока распознаются только русскоязычные сообщения."
                ),
            }
            await message.answer(
                answers.get(error.reason, "Не удалось распознать речь.")
            )
            return
        if lead is None:
            await message.answer(
                "Речь распознана, но не понял, какая услуга нужна. " + REQUEST_EXAMPLES
            )
            return
        await message.answer(
            f"Заявка принята: {CATEGORY_LABELS[lead.category]}. Статус: new."
        )

    return dispatcher


def _format_lead(lead: LeadDTO) -> str:
    source = lead.transcription or lead.original_text
    if lead.message_kind is MessageKind.VOICE:
        source = f"🎙 Голосовое\nРасшифровка: {source}"
    return (
        f"#{lead.id[:8]} · {CATEGORY_LABELS[lead.category]} · {lead.status.value}\n"
        f"@{lead.username or 'без username'}\n{source[:700]}"
    )
