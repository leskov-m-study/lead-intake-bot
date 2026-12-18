import logging

from aiogram import Dispatcher
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, ExceptionTypeFilter
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import ErrorEvent, Message

from lead_intake.adapters.telegram.drafts import CATEGORY_LABELS, draft_router
from lead_intake.adapters.telegram.lead_chat import lead_chat_router
from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.storage_errors import LeadSaveError, UserRegistrationError
from lead_intake.application.use_cases.change_lead_status import ChangeLeadStatus
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.application.use_cases.register_user import RegisterUser
from lead_intake.application.use_cases.reply_to_lead import ReplyToLead
from lead_intake.domain.lead import MessageKind, Status

logger = logging.getLogger(__name__)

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
    reply_to_lead: ReplyToLead | None = None,
) -> Dispatcher:
    dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())

    @dispatcher.errors(ExceptionTypeFilter(LeadSaveError))
    async def lead_save_failed(event: ErrorEvent) -> None:
        logger.error("Could not process lead draft", exc_info=event.exception)
        callback = event.update.callback_query
        if callback is not None:
            await callback.answer("Не удалось обработать заявку. Попробуйте ещё раз.")
        elif event.update.message is not None:
            await event.update.message.answer(
                "Не удалось обработать заявку. Попробуйте ещё раз или откройте /draft."
            )

    @dispatcher.message(Command("start"))
    async def start(message: Message) -> None:
        if message.chat.type == ChatType.PRIVATE and message.from_user is not None:
            try:
                await register_user.execute(
                    message.from_user.id,
                    message.from_user.username,
                    message.from_user.full_name,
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

    if reply_to_lead is not None:
        dispatcher.include_router(lead_chat_router(reply_to_lead))
    dispatcher.include_router(draft_router(receive_lead))
    return dispatcher


def _format_lead(lead: LeadDTO) -> str:
    source = lead.transcription or lead.original_text
    if lead.message_kind is MessageKind.VOICE:
        source = f"🎙 Голосовое\nРасшифровка: {source}"
    return (
        f"#{lead.id[:8]} · {CATEGORY_LABELS[lead.category]} · {lead.status.value}\n"
        f"@{lead.username or 'без username'}\n"
        f"Описание: {(lead.description or lead.original_text)[:700]}\n"
        f"Срок: {(lead.deadline or 'Не указан')[:200]}\n"
        f"Бюджет: {(lead.budget or 'Не указан')[:200]}\n{source[:700]}"
    )
