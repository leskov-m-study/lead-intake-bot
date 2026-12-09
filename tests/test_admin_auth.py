import asyncio
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from lead_intake.adapters import admin_auth
from lead_intake.adapters.admin import COOKIE, EditLead, ListLeads, create_app
from lead_intake.adapters.admin_auth import SESSION_SECONDS, AdminAuth, Role
from lead_intake.application.dto.lead import LeadDTO
from lead_intake.domain.lead import Category, MessageKind, Status

ADMIN_PASSWORD = "admin-password"
VIEWER_PASSWORD = "viewer-password"
LEAD_ID = "00000000-0000-0000-0000-000000000001"
EDIT_PATH = f"/leads/{LEAD_ID}"


@pytest.fixture
def admin_app(monkeypatch):
    lead = LeadDTO(
        id=LEAD_ID,
        telegram_user_id=101,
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

    @asynccontextmanager
    async def connected():
        app = create_app(None, ADMIN_PASSWORD, viewer_password=VIEWER_PASSWORD)
        async with TestClient(
            TestServer(app), cookie_jar=CookieJar(unsafe=True)
        ) as client:
            yield client

    return connected, list_leads, edit_lead


async def login(client, password):
    response = await client.post(
        "/login",
        headers={"Origin": str(client.make_url("/").origin())},
        data={"password": password},
        allow_redirects=False,
    )
    assert response.status == 303
    assert response.headers["Location"] == "/"
    cookie = response.cookies[COOKIE]
    assert cookie["httponly"]
    assert cookie["samesite"] == "Strict"
    return cookie.value


def csrf_token(html):
    return re.search(r'name="csrf" value="([^"]+)"', html)[1]


def test_anonymous_requests_cannot_access_leads(admin_app):
    connected, list_leads, edit_lead = admin_app

    async def scenario():
        async with connected() as client:
            dashboard = await client.get("/")
            assert "Вход в админку" in await dashboard.text()
            response = await client.post(EDIT_PATH, allow_redirects=False)
            assert response.status == 303
            list_leads.assert_not_awaited()
            edit_lead.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("password", "can_edit"),
    [(VIEWER_PASSWORD, False), (ADMIN_PASSWORD, True)],
)
def test_role_controls_web_and_server_permissions(admin_app, password, can_edit):
    connected, list_leads, edit_lead = admin_app

    async def scenario():
        async with connected() as client:
            await login(client, password)
            dashboard = await client.get("/")
            html = await dashboard.text()
            assert "Нужен сайт" in html
            assert ("Редактировать" in html) is can_edit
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


@pytest.mark.parametrize(
    ("updated", "message"),
    [(True, "Заявка обновлена."), (False, "Заявка уже изменилась.")],
)
def test_edit_notice_disappears_on_reload(admin_app, updated, message):
    connected, _, edit_lead = admin_app
    edit_lead.return_value = updated

    async def scenario():
        async with connected() as client:
            await login(client, ADMIN_PASSWORD)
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
            token = await login(client, ADMIN_PASSWORD)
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
    auth = AdminAuth(ADMIN_PASSWORD, None)
    valid = auth.login(ADMIN_PASSWORD)
    assert auth.session(valid).role is Role.ADMIN
    assert auth.login("wrong-password") is None
    assert auth.session("invalid-cookie") is None

    now = admin_auth.time()
    with monkeypatch.context() as patch:
        patch.setattr(admin_auth, "time", lambda: now - SESSION_SECONDS - 1)
        expired = auth.login(ADMIN_PASSWORD)
    assert auth.session(expired) is None
