import asyncio
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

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
from lead_intake.domain.access import Permission
from lead_intake.domain.lead import Category, MessageKind, Status

GUEST_ID = 101
ADMIN_ID = 102
LEAD_ID = "00000000-0000-0000-0000-000000000001"
EDIT_PATH = f"/leads/{LEAD_ID}"


@pytest.fixture
def admin_app(monkeypatch):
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
    permissions = AsyncMock(
        side_effect=lambda user_id: frozenset(
            Permission if user_id == ADMIN_ID else {Permission.READ_OWN_LEADS}
        )
    )

    @asynccontextmanager
    async def uow(_database_url):
        yield SimpleNamespace(
            users=SimpleNamespace(permissions=permissions), commit=AsyncMock()
        )

    monkeypatch.setattr(admin, "PostgresUnitOfWork", uow)

    @asynccontextmanager
    async def connected():
        app = create_app(None, telegram_login=telegram)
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
