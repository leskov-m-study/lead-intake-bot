import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.types import CallbackQuery, Message, Update

from lead_intake.adapters.classification.keyword import KeywordClassifier
from lead_intake.adapters.telegram.bot import create_dispatcher
from lead_intake.application.transcription_errors import (
    SpeechRecognitionRejected,
    SpeechRecognitionUnavailable,
)
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.application.use_cases.register_user import RegisterUser
from lead_intake.domain.lead import Category, MessageKind, Status

ADMIN_ID = 101


@pytest.fixture
def telegram(monkeypatch):
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    drafts = {}
    leads = {}

    def save(chat, user, draft, previous_token):
        current = drafts.get((chat, user))
        if (current.token if current else None) != previous_token:
            return False
        drafts[chat, user] = draft
        return True

    def delete(chat, user, token):
        current = drafts.get((chat, user))
        if current is None or current.token != token:
            return False
        del drafts[chat, user]
        return True

    repository = AsyncMock(
        add=AsyncMock(side_effect=lambda lead: leads.update({lead.id: lead})),
        get=AsyncMock(side_effect=leads.get),
    )
    uow = MagicMock(
        leads=repository,
        users=AsyncMock(),
        drafts=AsyncMock(
            get=AsyncMock(side_effect=lambda chat, user: drafts.get((chat, user))),
            save=AsyncMock(side_effect=save),
            delete=AsyncMock(side_effect=delete),
        ),
    )
    uow.__aenter__.return_value = uow
    uow.commit = AsyncMock()
    transcriber = AsyncMock()
    list_leads = AsyncMock()
    dispatcher = create_dispatcher(
        frozenset({ADMIN_ID}),
        ReceiveLead(lambda: uow, KeywordClassifier(), transcriber),
        list_leads,
        AsyncMock(),
        RegisterUser(lambda: uow),
    )

    def send(*, chat_type="private", user_id=ADMIN_ID, action=None, **content):
        sender = {"id": user_id, "is_bot": False, "first_name": "User"}
        message = {
            "message_id": 1,
            "date": 1700000000,
            "chat": {
                "id": user_id if chat_type == "private" else -100,
                "type": chat_type,
            },
            "from": sender,
            **content,
        }
        if action is None:
            event = {"message": message}
        else:
            if not action.startswith("draft:"):
                keyboard = answer.call_args.kwargs["reply_markup"].inline_keyboard
                action = next(
                    button.callback_data
                    for row in keyboard
                    for button in row
                    if button.callback_data.endswith(f":{action}")
                )
            event = {
                "callback_query": {
                    "id": "test",
                    "from": sender,
                    "message": message,
                    "chat_instance": "chat",
                    "data": action,
                }
            }
        update = Update.model_validate({"update_id": 1, **event})

        async def feed():
            async with Bot("123456:test").context() as bot:
                await dispatcher.feed_update(bot, update)

        asyncio.run(feed())

    return send, answer, uow, transcriber, list_leads


def test_start_registers_user(telegram):
    send, answer, uow, _, _ = telegram

    send(text="/start", user_id=102)

    uow.users.register.assert_awaited_once_with(102, None, "User")
    uow.commit.assert_awaited_once()
    assert "Опишите задачу" in answer.call_args.args[0]


def test_complete_details_show_card_and_confirm_only_once(telegram):
    send, answer, uow, transcriber, _ = telegram
    text = "Нужен сайт для кофейни до 25 декабря, бюджет 70 000 рублей"

    send(text=text)

    assert "Черновик заявки" in answer.call_args.args[0]
    assert "Срок: до 25 декабря" in answer.call_args.args[0]
    assert "Бюджет: 70 000 рублей" in answer.call_args.args[0]
    uow.leads.add.assert_not_awaited()
    token = answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data

    send(action=token)
    send(action=token)

    lead = uow.leads.add.call_args.args[0]
    assert lead.original_text == text and lead.description == text
    assert lead.category is Category.WEBSITE
    assert lead.status is Status.NEW
    assert lead.message_kind is MessageKind.TEXT
    uow.leads.add.assert_awaited_once()
    transcriber.transcribe.assert_not_awaited()
    assert f"Заявка №{lead.id[:8]} принята" in answer.call_args.args[0]


def test_asks_only_missing_and_allows_skips(telegram):
    send, answer, uow, _, _ = telegram
    send(text="Хочу сайт к 20 декабря")
    assert answer.call_args.args[0] == "Какой у вас бюджет?"
    send(action="skip")
    assert "Бюджет: Пока не знаю" in answer.call_args.args[0]
    send(action="send")
    assert uow.leads.add.call_args.args[0].budget is None


def test_manual_review_and_editing_preserve_original(telegram):
    send, answer, uow, _, _ = telegram
    original = "Хочу смешные ссылки про котят, бюджет до 100 тыс."
    send(text=original)
    assert "Выберите категорию" in answer.call_args.args[0]
    send(action="category_unknown")
    assert "К какому сроку" in answer.call_args.args[0]
    send(action="skip")
    send(action="edit_description")
    send(text="Подборка ссылок")
    assert "Описание: Подборка ссылок" in answer.call_args.args[0]
    send(action="edit_category")
    send(action="category_other")
    assert "Категория: другой запрос" in answer.call_args.args[0]
    send(action="edit_category")
    send(action="category_unknown")
    send(action="edit_deadline")
    send(text="В следующую пятницу")
    send(action="edit_budget")
    send(text="120 000 рублей")
    send(action="send")

    lead = uow.leads.add.call_args.args[0]
    assert lead.original_text == original
    assert lead.description == "Подборка ссылок"
    assert lead.category is Category.UNKNOWN
    assert lead.deadline == "В следующую пятницу"
    assert lead.budget == "120 000 рублей"


def test_cancel_invalidates_old_confirmation_button(telegram):
    send, answer, uow, _, _ = telegram
    send(text="Нужен сайт завтра, бюджет 50 тыс.")
    token = answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    send(action="cancel")
    send(action=token)
    uow.leads.add.assert_not_awaited()


VOICE = {"file_id": "voice-id", "file_unique_id": "unique-id", "duration": 3}


def test_receives_voice(telegram):
    send, answer, uow, transcriber, _ = telegram
    transcription = "Нужен лендинг через две недели за 30 тысяч рублей"
    transcriber.transcribe.return_value = transcription

    send(voice=VOICE)

    transcriber.transcribe.assert_awaited_once_with("voice-id")
    uow.leads.add.assert_not_awaited()
    assert "Черновик заявки" in answer.call_args.args[0]
    send(action="send")
    lead = uow.leads.add.call_args.args[0]
    assert lead.voice_file_id == "voice-id"
    assert lead.transcription == transcription
    assert lead.category is Category.LANDING_PAGE
    assert lead.message_kind is MessageKind.VOICE
    uow.leads.add.assert_awaited_once()
    assert "принята" in answer.call_args.args[0]


@pytest.mark.parametrize("content", [{"text": "Нужен сайт"}, {"voice": VOICE}])
def test_reports_storage_failure(telegram, content, caplog):
    send, answer, uow, transcriber, _ = telegram
    transcriber.transcribe.return_value = "Нужен сайт"
    uow.__aenter__.side_effect = OSError("database unavailable")

    send(**content)

    uow.commit.assert_not_awaited()
    assert "Не удалось обработать заявку" in answer.call_args.args[0]
    assert "database unavailable" in caplog.text


@pytest.mark.parametrize(
    ("error", "reply", "logs_error"),
    [
        (
            SpeechRecognitionRejected("unreadable_audio"),
            "Запишите голосовое заново",
            False,
        ),
        (SpeechRecognitionRejected("too_long"), "не длиннее 5 минут", False),
        (
            SpeechRecognitionUnavailable("ASR unavailable"),
            "отправить заявку текстом",
            True,
        ),
    ],
)
def test_reports_voice_failure(telegram, error, reply, logs_error, caplog):
    send, answer, uow, transcriber, _ = telegram
    transcriber.transcribe.side_effect = error

    send(voice=VOICE)

    uow.leads.add.assert_not_awaited()
    assert reply in answer.call_args.args[0]
    assert ("ASR unavailable" in caplog.text) is logs_error


@pytest.mark.parametrize(
    ("chat_type", "user_id", "reply"),
    [
        ("supergroup", ADMIN_ID, "в личном чате"),
        ("private", 102, "только администратору"),
    ],
)
def test_restricts_lead_list(telegram, chat_type, user_id, reply):
    send, answer, _, _, list_leads = telegram

    send(text="/leads", chat_type=chat_type, user_id=user_id)

    list_leads.execute.assert_not_awaited()
    assert reply in answer.call_args.args[0]


def test_admin_can_list_leads_in_private(telegram):
    send, answer, _, _, list_leads = telegram
    list_leads.execute.return_value = []

    send(text="/leads")

    list_leads.execute.assert_awaited_once()
    answer.assert_awaited_once_with("Заявок пока нет.")
