import asyncio
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from lead_intake.adapters import admin, admin_auth
from lead_intake.adapters.admin import (
    COOKIE,
    EditLead,
    ListLeads,
    create_app,
    daily_lead_counts,
)
from lead_intake.adapters.admin_auth import SESSION_SECONDS, AdminAuth
from lead_intake.adapters.telegram_login import CALLBACK_PATH, TelegramLogin
from lead_intake.application.dto.lead import LeadDTO
from lead_intake.domain.access import Permission, Role, User
from lead_intake.domain.attachment import Attachment
from lead_intake.domain.lead import Category, MessageKind, Status
from lead_intake.domain.lead_message import LeadMessage

GUEST_ID = 101
ADMIN_ID = 102
MANAGER_ID = 103
COLLEAGUE_ID = 105
LEAD_ID = "00000000-0000-0000-0000-000000000001"
EDIT_PATH = f"/leads/{LEAD_ID}"
CHAT_PATH = f"{EDIT_PATH}/chat"
ASSIGNMENT_PATH = f"{EDIT_PATH}/assignment"
FILE_ID = UUID("00000000-0000-0000-0000-000000000057")
PHOTO_ID = UUID("00000000-0000-0000-0000-000000000058")


@pytest.fixture
def role_grants():
    manager_grants = frozenset({
        Permission.READ_LEADS, Permission.READ_OWN_LEADS, Permission.EDIT_LEADS,
    })
    return {
        ADMIN_ID: frozenset(Permission),
        MANAGER_ID: manager_grants,
        COLLEAGUE_ID: manager_grants,
    }


@pytest.fixture
def admin_app(monkeypatch, role_grants):
    lead = LeadDTO(
        id=LEAD_ID,
        telegram_user_id=GUEST_ID,
        username=None,
        original_text="Нужен сайт",
        message_kind=MessageKind.TEXT,
        category=Category.WEBSITE,
        status=Status.NEW,
        created_at=datetime.now(UTC),
        voice_file_id=None,
        transcription=None,
    )
    list_leads = AsyncMock(return_value=[lead])
    edit_lead = AsyncMock(return_value=True)
    monkeypatch.setattr(ListLeads, "execute", list_leads)
    monkeypatch.setattr(EditLead, "execute", edit_lead)
    telegram = TelegramLogin(
        "123456789", "test-secret", "https://example.com" + CALLBACK_PATH, None
    )
    monkeypatch.setattr(
        telegram, "finish", AsyncMock(side_effect=lambda _, _state, code: int(code))
    )
    managers = {
        item.telegram_user_id: item
        for item in (
            User(MANAGER_ID, None, frozenset({Role.MANAGER}), "Первый менеджер"),
            User(COLLEAGUE_ID, "teammate", frozenset({Role.MANAGER})),
        )
    }
    permissions = AsyncMock(
        side_effect=lambda user: role_grants.get(
            user, frozenset({Permission.READ_OWN_LEADS})
        )
    )
    chat_history = {}
    attachments = {}

    def store_message(lead_id, author_id, role, body, request_id):
        messages = chat_history.setdefault(lead_id, {})
        key = (author_id, request_id)
        if key in messages:
            return None
        messages[key] = LeadMessage(
            author_id, f"user{author_id}", role, body, datetime.now(UTC)
        )
        return sum(len(items) for items in chat_history.values())

    def assign(lead_id, manager_id, expected_assignee_id):
        for index, item in enumerate(list_leads.return_value):
            if item.id == lead_id and item.assignee_id == expected_assignee_id:
                list_leads.return_value[index] = replace(
                    item,
                    assignee_id=manager_id,
                    assignee_name=managers[manager_id].label,
                )
                return True
        return False

    @asynccontextmanager
    async def uow(_database_url):
        yield SimpleNamespace(
            users=SimpleNamespace(
                permissions=permissions,
                lock_manager=AsyncMock(side_effect=lambda user: user in managers),
                list_managers=AsyncMock(return_value=list(managers.values())),
            ),
            leads=SimpleNamespace(
                get=AsyncMock(
                    side_effect=lambda lead_id, **kwargs: next(
                        (
                            item
                            for item in list_leads.return_value
                            if item.id == lead_id
                        ),
                        None,
                    )
                ),
                assign=AsyncMock(side_effect=assign),
            ),
            lead_messages=SimpleNamespace(
                list=AsyncMock(
                    side_effect=lambda lead_id: list(
                        chat_history.get(lead_id, {}).values()
                    )
                ),
                add=AsyncMock(side_effect=store_message),
                record_delivery=AsyncMock(),
            ),
            attachments=SimpleNamespace(
                list_leads=AsyncMock(
                    side_effect=lambda lead_ids: {
                        lead_id: [
                            item
                            for (owner, _), (item, _) in attachments.items()
                            if owner == lead_id
                        ]
                        for lead_id in lead_ids
                    }
                ),
                list_lead=AsyncMock(
                    side_effect=lambda lead_id: [
                        item
                        for (owner, _), (item, _) in attachments.items()
                        if owner == lead_id
                    ]
                ),
                get_lead=AsyncMock(
                    side_effect=lambda lead_id, item_id: attachments.get(
                        (lead_id, item_id), (None, None)
                    )[0]
                ),
                read_lead=AsyncMock(
                    side_effect=lambda lead_id, item_id, start, stop: attachments[
                        lead_id, item_id
                    ][1][start:stop]
                ),
            ),
            commit=AsyncMock(),
        )

    monkeypatch.setattr(admin, "PostgresUnitOfWork", uow)

    @asynccontextmanager
    async def connected(*, voice=False, files=False, with_telegram=False):
        if files:
            data = b"\x00\x00\x00\x18ftypisom"
            attachments[LEAD_ID, FILE_ID] = (
                Attachment(FILE_ID, "Демо.mp4", "video/mp4", len(data)),
                data,
            )
            photo = b"\xff\xd8\xffimage"
            attachments[LEAD_ID, PHOTO_ID] = (
                Attachment(PHOTO_ID, "Скриншот.jpg", "image/jpeg", len(photo)),
                photo,
            )
        if voice:
            list_leads.return_value = [
                replace(
                    lead,
                    telegram_user_id=ADMIN_ID,
                    message_kind=MessageKind.VOICE,
                    voice_file_id="voice-id",
                    transcription="Оригинальная расшифровка",
                    description="Подтверждённое описание",
                    deadline="до пятницы",
                    budget="50 000 ₽",
                )
            ]
        app = create_app(
            None,
            telegram_login=telegram,
            telegram_bot_token="123456:test" if voice or with_telegram else None,
        )
        async with TestServer(app) as server:
            jar = CookieJar(unsafe=True, treat_as_secure_origin=server.make_url("/"))
            async with TestClient(server, cookie_jar=jar) as client:
                yield client

    return connected, list_leads, edit_lead


async def login(client, telegram_user_id):
    start = await client.get("/auth/telegram", allow_redirects=False)
    assert start.status == 303
    state = parse_qs(urlsplit(start.headers["Location"]).query)["state"][0]
    response = await client.get(
        CALLBACK_PATH,
        params={"state": state, "code": str(telegram_user_id)},
        allow_redirects=False,
    )
    assert response.status == 303
    assert response.headers["Location"] == "/"
    cookie = response.cookies[COOKIE]
    assert cookie["httponly"]
    assert cookie["secure"] and cookie["samesite"] == "Lax"
    return cookie.value


def csrf_token(html):
    return re.search(r'name="csrf" value="([^"]+)"', html)[1]


def test_anonymous_requests_cannot_access_leads(admin_app):
    connected, list_leads, edit_lead = admin_app

    async def scenario():
        async with connected() as client:
            dashboard = await client.get("/")
            html = await dashboard.text()
            assert "Вход в админку" in html
            assert 'href="/auth/telegram"' in html
            assert 'type="password"' not in html
            password_attempt = await client.post("/login")
            assert password_attempt.status == 404
            assert COOKIE not in password_attempt.cookies
            response = await client.post(EDIT_PATH, allow_redirects=False)
            assert response.status == 303
            list_leads.assert_not_awaited()
            edit_lead.assert_not_awaited()

    asyncio.run(scenario())


def test_voice_card_and_audio_access(admin_app, monkeypatch):
    connected, list_leads, _ = admin_app

    @asynccontextmanager
    async def uow(_database_url):
        yield SimpleNamespace(
            users=SimpleNamespace(
                permissions=AsyncMock(
                    side_effect=lambda user_id: (
                        {Permission.READ_LEADS, Permission.MANAGE_USERS}
                        if user_id == ADMIN_ID
                        else {Permission.READ_OWN_LEADS}
                    )
                )
            ),
            leads=SimpleNamespace(
                get=AsyncMock(
                    side_effect=lambda _, **kwargs: list_leads.return_value[0]
                )
            ),
            attachments=SimpleNamespace(list_leads=AsyncMock(return_value={})),
            commit=AsyncMock(),
        )

    monkeypatch.setattr(admin, "PostgresUnitOfWork", uow)
    download = AsyncMock(return_value=BytesIO(b"OggS-audio"))
    monkeypatch.setattr(admin.Bot, "download", download)

    async def scenario():
        path = f"{EDIT_PATH}/voice"
        async with connected(voice=True) as client:
            anonymous = await client.get(path, allow_redirects=False)
            assert anonymous.status == 303
            await login(client, GUEST_ID)
            denied = await client.get(path)
            assert denied.status == 404
            download.assert_not_awaited()
        async with connected(voice=True) as client:
            await login(client, ADMIN_ID)
            dashboard = await client.get("/")
            html = await dashboard.text()
            assert "<audio controls" in html
            for value in (
                "Подтверждённое описание",
                "Оригинальная расшифровка",
                "до пятницы",
                "50 000 ₽",
            ):
                assert value in html
            audio = await client.get(path, headers={"Range": "bytes=0-3"})
            assert audio.status == 206 and await audio.read() == b"OggS"
            download.assert_awaited_once_with("voice-id", timeout=30)

    asyncio.run(scenario())


def test_attachment_uses_lead_access_and_supports_video_ranges(admin_app):
    connected, list_leads, _ = admin_app
    other_lead = replace(
        list_leads.return_value[0], id="00000000-0000-0000-0000-000000000002"
    )
    list_leads.return_value.append(other_lead)
    path = f"{EDIT_PATH}/attachments/{FILE_ID}"

    async def scenario():
        async with connected(files=True) as owner:
            assert (await owner.get(path, allow_redirects=False)).status == 303
            await login(owner, GUEST_ID)
            page = await owner.get(EDIT_PATH)
            html = await page.text()
            assert "Демо.mp4" in html and f'<video src="{path}"' in html
            photo_url = f"{EDIT_PATH}/attachments/{PHOTO_ID}"
            assert f'<img src="{photo_url}"' in html
            dashboard = await owner.get("/")
            cards = await dashboard.text()
            assert f'<img src="{photo_url}"' in cards
            assert cards.count("Скриншот.jpg") == 1
            assert f"/leads/{other_lead.id}/attachments/{PHOTO_ID}" not in cards
            image = await owner.get(photo_url)
            assert image.status == 200 and image.headers["Content-Type"] == "image/jpeg"
            assert (
                await owner.get(f"/leads/{other_lead.id}/attachments/{FILE_ID}")
            ).status == 404
            head = await owner.head(path)
            assert head.status == 200 and head.headers["Content-Length"] == "12"
            chunk = await owner.get(path, headers={"Range": "bytes=4-7"})
            assert chunk.status == 206 and await chunk.read() == b"ftyp"
            assert chunk.headers["Content-Type"] == "video/mp4"
            assert (
                await owner.get(path, headers={"Range": "bytes=20-30"})
            ).status == 416
        async with connected() as manager:
            await login(manager, MANAGER_ID)
            result = await manager.get(path + "?download=1")
            assert result.status == 200
            assert result.headers["Content-Disposition"].startswith("attachment;")
        async with connected() as other:
            await login(other, 104)
            assert (await other.get(path)).status == 404
            assert (
                await other.get(f"{EDIT_PATH}/attachments/{PHOTO_ID}")
            ).status == 404

    asyncio.run(scenario())


def test_only_staff_can_use_web_chat_and_post_sends_to_telegram(admin_app, monkeypatch):
    connected, list_leads, _ = admin_app
    transport = AsyncMock(return_value=SimpleNamespace(message_id=321))
    monkeypatch.setattr(admin.Bot, "send_message", transport)
    own_other = replace(
        list_leads.return_value[0], id="00000000-0000-0000-0000-000000000002"
    )
    list_leads.return_value.append(own_other)
    list_leads.return_value[0] = replace(
        list_leads.return_value[0], assignee_id=MANAGER_ID
    )
    question = "Нужен ли приём оплаты?"

    async def scenario():
        async with connected(with_telegram=True) as manager:
            await login(manager, MANAGER_ID)
            page = await manager.get(CHAT_PATH)
            empty = await page.text()
            assert page.status == 200 and "Сообщений пока нет" in empty
            data = {
                "body": question,
                "csrf": csrf_token(empty),
                "request_id": re.search(
                    r'name="request_id" value="([a-f0-9]+)"', empty
                )[1],
            }
            for _ in range(2):
                response = await manager.post(
                    CHAT_PATH, data=data, allow_redirects=False
                )
                assert response.status == 303
            transport.assert_awaited_once()
            assert transport.call_args.args[0] == GUEST_ID
            assert question in transport.call_args.args[1]
            assert transport.call_args.kwargs["reply_markup"].force_reply

        async with connected(with_telegram=True) as owner:
            await login(owner, GUEST_ID)
            dashboard = await (await owner.get("/")).text()
            assert "Открыть заявку" in dashboard and "Открыть чат" not in dashboard
            assert (await owner.get(CHAT_PATH)).status == 403
            details = await owner.get(EDIT_PATH)
            assert details.status == 200 and question not in await details.text()
            blocked = await owner.post(
                CHAT_PATH, data={**data, "csrf": csrf_token(dashboard)}
            )
            assert blocked.status == 403

        async with connected(with_telegram=True) as admin_client:
            await login(admin_client, ADMIN_ID)
            history = await (await admin_client.get(CHAT_PATH)).text()
            assert history.count(question) == 1
            assert f"Менеджер @user{MANAGER_ID}" in history
            assert "UTC</time>" in history
            second = await admin_client.get(f"/leads/{own_other.id}/chat")
            assert question not in await second.text()

        async with connected(with_telegram=True) as other_user:
            await login(other_user, 104)
            assert (await other_user.get(CHAT_PATH)).status == 404
        transport.assert_awaited_once()

    asyncio.run(scenario())


def test_assignment_claim_transfer_and_filters(admin_app):
    connected, list_leads, _ = admin_app
    list_leads.return_value[0] = replace(
        list_leads.return_value[0],
        description="Сайт для кофейни",
        status=Status.IN_PROGRESS,
    )
    other_lead = replace(
        list_leads.return_value[0],
        id="00000000-0000-0000-0000-000000000002",
        description="Сайт для магазина",
    )
    list_leads.return_value.append(other_lead)

    async def open_chat(client):
        return await (await client.get(CHAT_PATH)).text()

    async def assignment(client, html, action, **data):
        return await client.post(
            ASSIGNMENT_PATH,
            allow_redirects=False,
            data={"csrf": csrf_token(html), "action": action, **data},
        )

    async def scenario():
        async with (
            connected() as manager,
            connected(files=True) as colleague,
            connected() as admin_client,
            connected() as customer,
        ):
            for client, user in (
                (manager, MANAGER_ID),
                (colleague, COLLEAGUE_ID),
                (admin_client, ADMIN_ID),
                (customer, GUEST_ID),
            ):
                await login(client, user)
            manager_page = await (await manager.get(EDIT_PATH)).text()
            colleague_page = await (await colleague.get(EDIT_PATH)).text()
            assert (await manager.get(CHAT_PATH)).status == 403
            assert "Редактировать" not in manager_page
            dashboard = await (await manager.get("/")).text()
            assert re.findall(r"<strong>(\d+)</strong>", dashboard) == ["0"] * 5
            customer_page = await (await customer.get(EDIT_PATH)).text()
            assert "Не назначен" in manager_page and "Взять заявку" in manager_page
            assert "Взять заявку" not in customer_page
            assert (await assignment(customer, customer_page, "claim")).status == 403
            assert (await assignment(manager, manager_page, "claim")).status == 303
            lost = await assignment(colleague, colleague_page, "claim")
            assert lost.status == 404
            paths = [EDIT_PATH, CHAT_PATH, f"{EDIT_PATH}/attachments/{FILE_ID}"]
            for path in paths:
                assert (await colleague.get(path)).status == 404
            csrf = csrf_token(colleague_page)
            for path in (EDIT_PATH, CHAT_PATH):
                blocked = await colleague.post(path, data={"csrf": csrf})
                assert blocked.status == 404
            mine = await (
                await manager.get("/?assignment=mine&status=in_progress")
            ).text()
            free = await (await manager.get("/?assignment=unassigned")).text()
            assert "Сайт для кофейни" in mine and "Сайт для магазина" not in mine
            assert "Сайт для магазина" in free and "Сайт для кофейни" not in free
            for html in (mine, free):
                assert re.findall(r"<strong>(\d+)</strong>", html) == [
                    "1", "0", "1", "0", "0",
                ]

            manager_page = await open_chat(manager)
            assert "Передать заявку" in manager_page
            transfer = {
                "manager_id": str(COLLEAGUE_ID),
                "expected_assignee_id": str(MANAGER_ID),
            }
            denied = await assignment(
                colleague, colleague_page, "transfer", **transfer
            )
            assert denied.status == 404
            invalid = await assignment(
                manager,
                manager_page,
                "transfer",
                **{**transfer, "manager_id": str(GUEST_ID)},
            )
            assert invalid.status == 400
            assert (
                await assignment(manager, manager_page, "transfer", **transfer)
            ).status == 303
            handed_over = await open_chat(colleague)
            assert "@teammate" in handed_over and "Сайт для кофейни" in handed_over
            assert "В работе" in handed_over and "Передать заявку" in handed_over
            assert (await manager.get(CHAT_PATH)).status == 404
            assert (await manager.get(EDIT_PATH)).status == 404
            stale = await assignment(
                admin_client,
                await open_chat(admin_client),
                "transfer",
                manager_id=str(MANAGER_ID),
                expected_assignee_id=str(MANAGER_ID),
            )
            assert "assignment_result=conflict" in stale.headers["Location"]
            restored = await assignment(
                admin_client,
                await open_chat(admin_client),
                "transfer",
                manager_id=str(MANAGER_ID),
                expected_assignee_id=str(COLLEAGUE_ID),
            )
            assert restored.status == 303
            assert "Первый менеджер" in await (await customer.get(EDIT_PATH)).text()

    asyncio.run(scenario())


def test_counts_and_access_follow_manager_role_in_same_session(admin_app, role_grants):
    connected, list_leads, _ = admin_app
    sample = list_leads.return_value[0]

    def make_lead(number, description, **fields):
        return replace(
            sample,
            id=f"00000000-0000-0000-0000-{number:012d}",
            description=description,
            **fields,
        )

    personal = make_lead(
        2, "Своя заявка", telegram_user_id=MANAGER_ID,
        assignee_id=COLLEAGUE_ID, status=Status.DONE,
    )
    assigned = make_lead(3, "Назначена мне", assignee_id=MANAGER_ID)
    colleague = make_lead(4, "Назначена коллеге", assignee_id=COLLEAGUE_ID)
    list_leads.return_value.extend([personal, assigned, colleague])

    async def scenario():
        async with connected() as client:
            manager_grants = role_grants.pop(MANAGER_ID)
            await login(client, MANAGER_ID)
            initial = await (await client.get("/")).text()
            assert re.findall(r"<strong>(\d+)</strong>", initial) == [
                "1", "0", "0", "1", "0",
            ]
            role_grants[MANAGER_ID] = manager_grants
            dashboard = await (await client.get("/")).text()
            assert re.findall(r"<strong>(\d+)</strong>", dashboard) == [
                "2", "1", "0", "1", "0",
            ]
            assert "Назначена коллеге" not in dashboard
            assert 'id="activity-title"' not in dashboard
            personal_path = f"/leads/{personal.id}"
            assert (await client.get(personal_path)).status == 200
            assert (await client.get(f"{personal_path}/chat")).status == 403
            assert (await client.get(f"/leads/{assigned.id}/chat")).status == 200
            del role_grants[MANAGER_ID]
            assert (await client.get(f"/leads/{assigned.id}/chat")).status == 404
            revoked = await (await client.get("/")).text()
            assert re.findall(r"<strong>(\d+)</strong>", revoked) == [
                "1", "0", "0", "1", "0",
            ]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("telegram_user_id", "can_edit"),
    [(GUEST_ID, False), (ADMIN_ID, True)],
)
def test_role_controls_web_and_server_permissions(
    admin_app, telegram_user_id, can_edit
):
    connected, list_leads, edit_lead = admin_app

    async def scenario():
        async with connected() as client:
            await login(client, telegram_user_id)
            dashboard = await client.get("/")
            html = await dashboard.text()
            assert "Нужен сайт" in html
            assert ("Редактировать" in html) is can_edit
            assert ('id="activity-title"' in html) is can_edit
            assert html.count("<meter ") == (7 if can_edit else 0)
            list_leads.assert_awaited_once()

            data = {
                "csrf": csrf_token(html),
                "category": "website",
                "status": "in_progress",
                "previous_category": "website",
                "previous_status": "new",
            }
            response = await client.post(EDIT_PATH, data=data, allow_redirects=False)
            if can_edit:
                assert response.status == 303
                assert response.headers["Location"] == f"/#{LEAD_ID}"
                edit_lead.assert_awaited_once()
            else:
                assert response.status == 403
                edit_lead.assert_not_awaited()

    asyncio.run(scenario())


def test_daily_activity_uses_utc_and_keeps_days_without_leads(admin_app):
    _, list_leads, _ = admin_app
    lead = list_leads.return_value[0]
    dates = [
        "2026-12-03T00:01:00+05:00",
        "2026-12-03T05:01:00+05:00",
        "2026-12-09T00:10:00+05:00",
        "2026-12-08T23:59:00+00:00",
        "2026-12-10T00:00:00+00:00",
    ]
    leads = [replace(lead, created_at=datetime.fromisoformat(value)) for value in dates]

    activity = daily_lead_counts(leads, date(2026, 12, 9))

    assert [day.day for day, _ in activity] == list(range(3, 10))
    assert [count for _, count in activity] == [1, 0, 0, 0, 0, 2, 0]


@pytest.mark.parametrize(
    ("updated", "message"),
    [(True, "Заявка обновлена."), (False, "Заявка уже изменилась.")],
)
def test_edit_notice_disappears_on_reload(admin_app, updated, message):
    connected, _, edit_lead = admin_app
    edit_lead.return_value = updated

    async def scenario():
        async with connected() as client:
            await login(client, ADMIN_ID)
            dashboard = await client.get("/")
            response = await client.post(
                EDIT_PATH,
                data={
                    "csrf": csrf_token(await dashboard.text()),
                    "category": "website",
                    "status": "in_progress",
                    "previous_category": "website",
                    "previous_status": "new",
                },
                allow_redirects=False,
            )
            target = response.headers["Location"]
            assert target == f"/#{LEAD_ID}"
            first = await client.get(target)
            assert message in await first.text()
            refreshed = await client.get(target)
            assert refreshed.status == 200
            assert message not in await refreshed.text()
            edit_lead.assert_awaited_once()

    asyncio.run(scenario())


def test_csrf_and_logout(admin_app):
    connected, _, edit_lead = admin_app

    async def scenario():
        async with connected() as client:
            token = await login(client, ADMIN_ID)
            dashboard = await client.get("/")
            csrf = csrf_token(await dashboard.text())

            response = await client.post(EDIT_PATH, data={"csrf": "invalid"})
            assert response.status == 403
            edit_lead.assert_not_awaited()

            response = await client.post(
                "/logout", data={"csrf": csrf}, allow_redirects=False
            )
            assert response.status == 303
            assert response.cookies[COOKIE].value == ""
            dashboard = await client.get("/", cookies={COOKIE: token})
            assert "Вход в админку" in await dashboard.text()

    asyncio.run(scenario())


def test_rejects_invalid_and_expired_jwt(monkeypatch):
    auth = AdminAuth()
    valid = auth.login_telegram(ADMIN_ID)
    assert auth.session(valid).telegram_user_id == ADMIN_ID
    assert auth.session(auth.login_telegram(0)) is None
    assert auth.session("invalid-cookie") is None

    now = admin_auth.time()
    with monkeypatch.context() as patch:
        patch.setattr(admin_auth, "time", lambda: now - SESSION_SECONDS - 1)
        expired = auth.login_telegram(ADMIN_ID)
    assert auth.session(expired) is None
