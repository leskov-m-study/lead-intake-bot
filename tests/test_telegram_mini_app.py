import asyncio
import json
import re
from base64 import urlsafe_b64encode
from contextlib import asynccontextmanager
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lead_intake.adapters import admin, telegram_mini_app
from lead_intake.adapters.telegram_login import TelegramLogin
from lead_intake.domain.access import Permission

BOT_ID = "123456789"
ORIGIN = "https://leads.example.com"
USER_ID = 101


def signed_init_data(key, *, bot_id=BOT_ID, timestamp=None):
    fields = {
        "auth_date": str(int(time()) if timestamp is None else timestamp),
        "query_id": "test-query",
        "user": json.dumps({"id": USER_ID, "first_name": "User"}),
    }
    signed = "\n".join(
        [f"{bot_id}:WebAppData"] + [f"{name}={fields[name]}" for name in sorted(fields)]
    )
    signature = urlsafe_b64encode(key.sign(signed.encode())).decode().rstrip("=")
    return urlencode(dict(fields, signature=signature, hash="unused-by-ed25519"))


def test_init_data_requires_signature_for_the_right_bot_and_is_recent(monkeypatch):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(telegram_mini_app, "TELEGRAM_PUBLIC_KEY", key.public_key())
    verify = telegram_mini_app.verify_init_data
    valid = signed_init_data(key)
    assert verify(valid, BOT_ID) == USER_ID
    assert verify(valid, "987654321") is None
    assert verify(valid.replace("101", "102", 1), BOT_ID) is None
    assert verify(valid + "&auth_date=0", BOT_ID) is None
    assert verify(signed_init_data(key, timestamp=int(time()) - 301), BOT_ID) is None
    assert verify(signed_init_data(key, timestamp=int(time()) + 31), BOT_ID) is None


def test_mini_app_uses_same_roles_and_an_independent_session(monkeypatch):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(telegram_mini_app, "TELEGRAM_PUBLIC_KEY", key.public_key())
    users = SimpleNamespace(permissions=AsyncMock(return_value=frozenset()))
    leads = AsyncMock(return_value=[])
    monkeypatch.setattr(admin.ListLeads, "execute", leads)

    @asynccontextmanager
    async def uow(_database_url):
        yield SimpleNamespace(users=users, commit=AsyncMock())

    monkeypatch.setattr(admin, "PostgresUnitOfWork", uow)

    async def scenario():
        login = TelegramLogin(
            BOT_ID, "client-secret", ORIGIN + admin.CALLBACK_PATH, None
        )
        async with TestClient(
            TestServer(admin.create_app(None, telegram_login=login))
        ) as client:
            standalone = await client.get("/")
            assert (
                "frame-ancestors 'none'"
                in standalone.headers["Content-Security-Policy"]
            )
            launcher = await client.get("/mini-app")
            assert (
                "https://web.telegram.org"
                in launcher.headers["Content-Security-Policy"]
            )
            assert "/static/mini_app.js" in await launcher.text()

            form = {"init_data": signed_init_data(key)}
            attempt = await client.post("/mini-app/login", data=form)
            assert attempt.status == 403
            users.permissions.assert_not_awaited()

            wrong_signature = {
                "init_data": signed_init_data(Ed25519PrivateKey.generate())
            }
            attempt = await client.post(
                "/mini-app/login",
                data=wrong_signature,
                headers={"Origin": ORIGIN},
                allow_redirects=False,
            )
            assert attempt.headers["Location"] == "/mini-app?error=telegram"
            users.permissions.assert_not_awaited()

            attempt = await client.post(
                "/mini-app/login",
                data=form,
                headers={"Origin": ORIGIN},
                allow_redirects=False,
            )
            assert attempt.headers["Location"] == "/mini-app?error=telegram-access"

            users.permissions.return_value = frozenset({Permission.READ_OWN_LEADS})
            signed_in = await client.post(
                "/mini-app/login",
                data=form,
                headers={"Origin": ORIGIN},
                allow_redirects=False,
            )
            assert signed_in.headers["Location"] == "/mini-app"
            header = signed_in.headers["Set-Cookie"]
            assert "Secure; HttpOnly; SameSite=None; Partitioned" in header
            cookie_name, token = header.split(";", 1)[0].split("=", 1)
            assert cookie_name == admin.MINI_COOKIE
            cookies = {cookie_name: token}

            dashboard = await client.get("/mini-app", cookies=cookies)
            html = await dashboard.text()
            assert 'action="/mini-app/logout"' in html
            assert 'id="activity-title"' not in html
            leads.assert_awaited_once_with(telegram_user_id=USER_ID)
            denied = await client.get("/mini-app/users", cookies=cookies)
            assert denied.status == 403

            users.permissions.return_value = frozenset(Permission)
            users.list = AsyncMock(return_value=[])
            users_page = await client.get("/mini-app/users", cookies=cookies)
            assert users_page.status == 200
            assert 'href="/mini-app"' in await users_page.text()
            outside = await client.get("/", cookies=cookies)
            assert "Войти через Telegram" in await outside.text()

            csrf = re.search(r'name="csrf" value="([^"]+)"', html)[1]
            logout = await client.post(
                "/mini-app/logout",
                data={"csrf": csrf},
                cookies=cookies,
                allow_redirects=False,
            )
            assert logout.headers["Location"] == "/mini-app?logout=1"
            assert "Max-Age=0" in logout.headers["Set-Cookie"]
            expired = await client.get("/mini-app", cookies=cookies)
            assert "/static/mini_app.js" in await expired.text()

    asyncio.run(scenario())
