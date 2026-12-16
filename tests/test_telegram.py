import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.types import Message, Update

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
    repository = AsyncMock()
    uow = MagicMock(leads=repository, users=AsyncMock())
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

    def send(*, chat_type="private", user_id=ADMIN_ID, **content):
        update = Update.model_validate(
            {
                "update_id": 1,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "chat": {
                        "id": 101 if chat_type == "private" else -100,
                        "type": chat_type,
                    },
                    "from": {"id": user_id, "is_bot": False, "first_name": "User"},
                    **content,
                },
            }
        )

        async def feed():
            async with Bot("123456:test").context() as bot:
                await dispatcher.feed_update(bot, update)

        asyncio.run(feed())

    return send, answer, uow, transcriber, list_leads


def test_start_registers_user(telegram):
    send, answer, uow, _, _ = telegram

    send(text="/start", user_id=102)

    uow.users.register.assert_awaited_once_with(102, None)
    uow.commit.assert_awaited_once()
    assert "Опишите задачу" in answer.call_args.args[0]


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Нужен сайт", Category.WEBSITE),
        ("Хочу смешные ссылки про котят", Category.UNKNOWN),
    ],
)
def test_receives_text(telegram, text, category):
    send, answer, uow, transcriber, _ = telegram

    send(text=text)

    lead = uow.leads.add.call_args.args[0]
    assert lead.original_text == text
    assert lead.category is category
    assert lead.status is Status.NEW
    assert lead.message_kind is MessageKind.TEXT
    uow.commit.assert_awaited_once()
    transcriber.transcribe.assert_not_awaited()
    assert "Заявка принята" in answer.call_args.args[0]


VOICE = {"file_id": "voice-id", "file_unique_id": "unique-id", "duration": 3}


@pytest.mark.parametrize(
    ("transcription", "category"),
    [
        ("Нужен лендинг", Category.LANDING_PAGE),
        ("Хочу смешные ссылки про котят", Category.UNKNOWN),
    ],
)
def test_receives_voice(telegram, transcription, category):
    send, answer, uow, transcriber, _ = telegram
    transcriber.transcribe.return_value = transcription

    send(voice=VOICE)

    transcriber.transcribe.assert_awaited_once_with("voice-id")
    lead = uow.leads.add.call_args.args[0]
    assert lead.voice_file_id == "voice-id"
    assert lead.transcription == transcription
    assert lead.category is category
    assert lead.message_kind is MessageKind.VOICE
    uow.commit.assert_awaited_once()
    assert "Заявка принята" in answer.call_args.args[0]


@pytest.mark.parametrize("content", [{"text": "Нужен сайт"}, {"voice": VOICE}])
def test_reports_storage_failure(telegram, content, caplog):
    send, answer, uow, transcriber, _ = telegram
    transcriber.transcribe.return_value = "Нужен сайт"
    uow.__aenter__.side_effect = OSError("database unavailable")

    send(**content)

    uow.commit.assert_not_awaited()
    assert "Не удалось подтвердить приём заявки" in answer.call_args.args[0]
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
