import logging
from dataclasses import replace
from uuid import UUID

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from lead_intake.adapters.telegram.attachments import (
    SUPPORTED_FORMATS,
    AttachmentRejected,
    download_attachment,
)
from lead_intake.adapters.telegram.status_notifications import NOTIFIED_STATUSES
from lead_intake.application.dto.receive_lead import ReceiveLeadRequest
from lead_intake.application.transcription_errors import (
    SpeechRecognitionRejected,
    SpeechRecognitionUnavailable,
)
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.domain.attachment import MAX_ATTACHMENTS, AttachmentUpload
from lead_intake.domain.lead import Category
from lead_intake.domain.lead_draft import DraftField, LeadDraft

logger = logging.getLogger(__name__)

CATEGORY_LABELS = {
    Category.DESIGN: "дизайн",
    Category.WEBSITE: "разработка сайта",
    Category.ONLINE_STORE: "интернет-магазин",
    Category.CRM: "CRM",
    Category.SEO: "SEO-продвижение",
    Category.LANDING_PAGE: "лендинг",
    Category.OTHER: "другой запрос",
    Category.UNKNOWN: "ручной разбор",
}
QUESTIONS = {
    DraftField.DESCRIPTION: "Напишите новое описание заявки.",
    DraftField.CATEGORY: "Выберите категорию услуги или отправьте на ручной разбор.",
    DraftField.DEADLINE: "К какому сроку нужна работа?",
    DraftField.BUDGET: "Какой у вас бюджет?",
}
ASR_ERRORS = {
    "unreadable_audio": "Не удалось прочитать аудио. Запишите голосовое заново.",
    "too_long": "Голосовое должно быть не длиннее 5 минут.",
    "no_speech": "Не удалось найти речь в голосовом сообщении.",
    "speech_too_short": "Запись слишком короткая. Попробуйте записать фразу длиннее.",
    "unsupported_language": "Пока распознаются только русскоязычные сообщения.",
}
OPTIONAL_FIELDS = {DraftField.DEADLINE, DraftField.BUDGET}
STALE_REPLY = "Черновик изменился. Откройте актуальную версию командой /draft."


async def show_draft(message: Message, draft: LeadDraft) -> None:
    def button(label: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            text=label, callback_data=f"draft:{draft.token}:{action}"
        )

    field = draft.pending
    if field is None:
        assert draft.category is not None
        text = (
            f"Черновик заявки\n\nОписание: {draft.description}\n"
            f"Категория: {CATEGORY_LABELS[draft.category]}\n"
            f"Срок: {draft.deadline or 'Пока не знаю'}\n"
            f"Бюджет: {draft.budget or 'Пока не знаю'}"
        )
        rows = [
            [button("Отправить заявку", "send")],
            [
                button("Изменить описание", "edit_description"),
                button("Изменить категорию", "edit_category"),
            ],
            [
                button("Изменить срок", "edit_deadline"),
                button("Изменить бюджет", "edit_budget"),
            ],
        ]
    else:
        text = (
            QUESTIONS[field]
            if draft.description
            else "Опишите задачу текстом или голосом."
        )
        rows = []
        if field is DraftField.CATEGORY:
            options = [
                button(label, f"category_{category.value}")
                for category, label in CATEGORY_LABELS.items()
                if category is not Category.UNKNOWN
            ]
            rows.extend([options[i : i + 2] for i in range(0, len(options), 2)])
            rows.append([button("Отправить на ручной разбор", "category_unknown")])
        elif field in OPTIONAL_FIELDS:
            rows.append([button("Пока не знаю", "skip")])
        if draft.editing is not None:
            rows.append([button("К карточке", "back")])
    if draft.attachments or field is None:
        text += "\n\nВложения:"
        if not draft.attachments:
            text += " нет"
        for index, item in enumerate(draft.attachments, 1):
            text += f"\n{index}. {item.name}"
            rows.append([button(f"Удалить файл {index}", f"remove_{index}")])
    rows.append([button("Добавить файл", "add_file")])
    rows.append([button("Отменить оформление", "cancel")])
    # Telegram limits each message. Keep the buttons attached to the final segment.
    while len(text) > 1800:
        await message.answer(text[:1800])
        text = text[1800:]
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def draft_router(receive_lead: ReceiveLead) -> Router:
    router = Router()
    router.message.filter(F.from_user)

    async def save_and_show(
        message: Message,
        user_id: int,
        draft: LeadDraft,
        *,
        editing: bool,
        upload: AttachmentUpload | None = None,
        remove_attachment: UUID | None = None,
    ) -> None:
        updated = await receive_lead.save(
            message.chat.id,
            user_id,
            draft,
            editing=editing,
            upload=upload,
            remove_attachment=remove_attachment,
        )
        if updated is None:
            await message.answer(STALE_REPLY)
        else:
            await show_draft(message, updated)

    async def describe(
        request: ReceiveLeadRequest, existing: LeadDraft | None
    ) -> LeadDraft:
        draft = await receive_lead.prepare(request)
        if existing is None:
            return draft
        return replace(draft, token=existing.token, attachments=existing.attachments)

    @router.message(Command("draft"))
    async def resume(message: Message) -> None:
        draft = await receive_lead.current(message.chat.id, message.from_user.id)
        if draft is None:
            await message.answer("Черновика нет. Опишите новую задачу.")
        else:
            await show_draft(message, draft)

    @router.message(Command("cancel"))
    async def cancel(message: Message) -> None:
        chat_id, user_id = message.chat.id, message.from_user.id
        draft = await receive_lead.current(chat_id, user_id)
        if draft is None:
            await message.answer("Черновика нет.")
        elif await receive_lead.cancel(chat_id, user_id, draft.token):
            await message.answer("Оформление отменено.")
        else:
            await message.answer(STALE_REPLY)

    @router.message(F.text)
    async def receive_text(message: Message) -> None:
        user_id = message.from_user.id
        text = message.text.strip()
        if not text:
            return

        draft = await receive_lead.current(message.chat.id, user_id)
        if draft is None or not draft.description:
            prepared = await describe(
                ReceiveLeadRequest(
                    user_id, message.from_user.username, text=message.text
                ),
                draft,
            )
            await save_and_show(message, user_id, prepared, editing=draft is not None)
            return
        field = draft.pending
        if field is None:
            await show_draft(message, draft)
            return
        value: str | Category
        if field is DraftField.CATEGORY:
            category = next(
                (
                    category
                    for category, label in CATEGORY_LABELS.items()
                    if label.casefold() == text.casefold()
                ),
                None,
            )
            category = category or await receive_lead.category(text)
            if category is None:
                await show_draft(message, draft)
                return
            value = category
        else:
            value = (
                ""
                if field in OPTIONAL_FIELDS
                and text.casefold() in {"не знаю", "пока не знаю"}
                else text
            )
        updated = replace(draft, **{field.value: value}, editing=None)
        await save_and_show(message, user_id, updated, editing=True)

    @router.message(F.voice)
    async def receive_voice(message: Message) -> None:
        if message.voice.duration > 300:
            await message.answer("Голосовое должно быть не длиннее 5 минут.")
            return
        if message.voice.file_size and message.voice.file_size > 20 * 1024 * 1024:
            await message.answer("Файл слишком большой. Максимальный размер — 20 МиБ.")
            return
        user_id = message.from_user.id
        current = await receive_lead.current(message.chat.id, user_id)
        if current is not None and current.description:
            await message.answer(
                "У вас есть черновик. Уточнения можно отправить текстом."
            )
            await show_draft(message, current)
            return
        await message.answer("🎧 Распознаю голосовое сообщение…")
        try:
            draft = await describe(
                ReceiveLeadRequest(
                    user_id,
                    message.from_user.username,
                    voice_file_id=message.voice.file_id,
                ),
                current,
            )
        except SpeechRecognitionUnavailable:
            logger.exception("Speech recognition failed")
            await message.answer(
                "Распознавание временно недоступно. Можно отправить заявку текстом."
            )
            return
        except SpeechRecognitionRejected as error:
            await message.answer(
                ASR_ERRORS.get(error.reason, "Не удалось распознать речь.")
            )
            return
        await save_and_show(message, user_id, draft, editing=current is not None)

    async def media_error(
        message: Message, draft: LeadDraft | None, reason: str
    ) -> None:
        await message.answer(
            f"{reason} Попробуйте отправить другой файл или продолжите без него."
        )
        caption = (message.caption or "").strip()
        if caption and (draft is None or not draft.description):
            user_id = message.from_user.id
            prepared = await describe(
                ReceiveLeadRequest(user_id, message.from_user.username, text=caption),
                draft,
            )
            await save_and_show(message, user_id, prepared, editing=draft is not None)
        elif draft is not None:
            await show_draft(message, draft)

    @router.message(F.photo | F.video | F.document)
    async def receive_media(message: Message) -> None:
        user_id = message.from_user.id
        current = await receive_lead.current(message.chat.id, user_id)
        if current is not None and len(current.attachments) >= MAX_ATTACHMENTS:
            await media_error(
                message,
                current,
                f"В черновике уже {MAX_ATTACHMENTS} файлов. Удалите один.",
            )
            return
        try:
            upload = await download_attachment(message)
        except AttachmentRejected as error:
            await media_error(message, current, str(error))
            return

        caption = (message.caption or "").strip()
        if current is None or (not current.description and caption):
            draft = await describe(
                ReceiveLeadRequest(user_id, message.from_user.username, text=caption),
                current,
            )
        else:
            draft = current
        await save_and_show(
            message, user_id, draft, editing=current is not None, upload=upload
        )

    @router.message(F.animation | F.audio | F.video_note | F.sticker)
    async def unsupported_media(message: Message) -> None:
        current = await receive_lead.current(message.chat.id, message.from_user.id)
        await media_error(
            message,
            current,
            f"Формат файла не поддерживается. Подойдут {SUPPORTED_FORMATS}.",
        )

    @router.callback_query(F.data.regexp(r"^draft:[0-9a-f]{32}:[a-z_0-9]+$"))
    async def draft_action(query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer("Откройте черновик командой /draft.")
            return
        message = query.message
        chat_id, user_id = message.chat.id, query.from_user.id
        _, token, action = query.data.split(":")
        if action == "send":
            lead = await receive_lead.confirm(chat_id, user_id, token)
            await query.answer()
            if lead is None:
                await message.answer(STALE_REPLY)
            else:
                status_label = NOTIFIED_STATUSES.get(lead.status, "Новая")
                await message.answer(
                    f"Заявка №{lead.id[:8]} принята. Статус: {status_label}."
                )
            return
        draft = await receive_lead.current(chat_id, user_id)
        if draft is None or draft.token != token:
            await query.answer(STALE_REPLY)
            return
        if action == "cancel":
            deleted = await receive_lead.cancel(chat_id, user_id, token)
            await query.answer()
            await message.answer("Оформление отменено." if deleted else STALE_REPLY)
            return

        if action == "add_file":
            await query.answer()
            await message.answer(
                "Отправьте скриншот или видео в этот чат. "
                f"До {MAX_ATTACHMENTS} файлов, каждый не больше 20 МБ."
            )
            return
        if action.startswith("remove_"):
            index = action.removeprefix("remove_")
            if (
                len(index) != 1
                or not index.isdigit()
                or not 1 <= int(index) <= len(draft.attachments)
            ):
                await query.answer(STALE_REPLY)
                return
            item = draft.attachments[int(index) - 1]
            await query.answer()
            await save_and_show(
                message, user_id, draft, editing=True, remove_attachment=item.id
            )
            return

        field = draft.pending
        if action == "back" and draft.editing is not None:
            updated = replace(draft, editing=None)
        elif action == "skip" and field in OPTIONAL_FIELDS:
            updated = replace(draft, **{field.value: ""}, editing=None)
        elif (
            field is DraftField.CATEGORY
            and action.removeprefix("category_") in Category
            and action.startswith("category_")
        ):
            updated = replace(
                draft, category=Category(action.removeprefix("category_")), editing=None
            )
        elif (
            field is None
            and action.startswith("edit_")
            and action.removeprefix("edit_") in DraftField
        ):
            updated = replace(draft, editing=DraftField(action.removeprefix("edit_")))
        else:
            await query.answer(STALE_REPLY)
            return
        await query.answer()
        await save_and_show(message, user_id, updated, editing=True)

    return router
