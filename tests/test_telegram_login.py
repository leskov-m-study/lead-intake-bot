import asyncio
import re
from base64 import b64decode, urlsafe_b64encode
from contextlib import asynccontextmanager
from dataclasses import replace
from hashlib import sha256
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from lead_intake.adapters import admin, telegram_login
from lead_intake.adapters.admin import COOKIE, EditLead, ListLeads, create_app
from lead_intake.adapters.telegram_login import (
    CALLBACK_PATH,
    FLOW_COOKIE,
    ISSUER,
    TelegramLogin,
)
from lead_intake.application.dto.lead import LeadDTO
from lead_intake.domain.access import Permission, Role, User
from lead_intake.domain.lead import Category, Lead, MessageKind, Status

CLIENT_ID = "123456789"
CLIENT_SECRET = "login-secret"
REDIRECT_URI = f"https://leads.example.com{CALLBACK_PATH}"
ADMIN_ID = 101
OTHER_ID = 102
EDIT_PATH = "/leads/00000000-0000-0000-0000-000000000001"


@pytest.mark.parametrize(
    ("failure", "target"),
    [
        (None, "/"),
        ("alternate_claim_format", "/"),
        ("manager", "/"),
        ("guest", "/"),
        ("unknown_account", "/?error=telegram-access"),
        ("invalid_state", "/?error=telegram"),
        ("missing_cookie", "/?error=telegram"),
        ("invalid_signature", "/?error=telegram"),
        ("expired_token", "/?error=telegram"),
        ("wrong_audience", "/?error=telegram"),
    ],
)
def test_telegram_login(monkeypatch, failure, target):
    async def scenario():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_key = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        public_key.update(kid="test-key", alg="RS256", use="sig")
        guest_lead = Lead.receive(
            OTHER_ID, None, "Нужен сайт", MessageKind.TEXT, Category.WEBSITE
        )
        guest_leads = [
            LeadDTO.from_entity(guest_lead),
            LeadDTO.from_entity(replace(guest_lead, id="finished", status=Status.DONE)),
        ]
        assigned = replace(guest_lead, assignee_id=OTHER_ID)
        role_leads = {
            "guest": guest_leads,
            "manager": [LeadDTO.from_entity(assigned)],
        }
        list_leads = AsyncMock(return_value=role_leads.get(failure, []))
        edit_lead = AsyncMock(return_value=True)
        monkeypatch.setattr(ListLeads, "execute", list_leads)
        monkeypatch.setattr(EditLead, "execute", edit_lead)
        permission_sets = {
            "manager": {
                Permission.READ_LEADS,
                Permission.READ_OWN_LEADS,
                Permission.EDIT_LEADS,
            },
            "guest": {Permission.READ_OWN_LEADS},
            "unknown_account": set(),
        }
        users = SimpleNamespace(
            bootstrap_admin=AsyncMock(),
            permissions=AsyncMock(
                return_value=frozenset(permission_sets.get(failure, Permission))
            ),
            list=AsyncMock(
                return_value=[
                    User(ADMIN_ID, "owner", frozenset({Role.ADMIN})),
                    User(OTHER_ID, "client", frozenset({Role.GUEST})),
                ]
            ),
            set_manager=AsyncMock(return_value=True),
        )

        @asynccontextmanager
        async def uow(_database_url):
            yield SimpleNamespace(
                users=users,
                leads=SimpleNamespace(get=AsyncMock(return_value=assigned)),
                attachments=SimpleNamespace(list_leads=AsyncMock(return_value={})),
                commit=AsyncMock(),
            )

        monkeypatch.setattr(admin, "PostgresUnitOfWork", uow)
        exchanges = []

        async def token(request):
            scheme, credentials = request.headers["Authorization"].split()
            assert scheme == "Basic"
            assert b64decode(credentials).decode() == f"{CLIENT_ID}:{CLIENT_SECRET}"
            payload = await request.post()
            exchanges.append(payload)
            now = int(time())
            signing_key = key
            if failure == "invalid_signature":
                signing_key = rsa.generate_private_key(
                    public_exponent=65537, key_size=2048
                )
            id_token = jwt.encode(
                {
                    "iss": ISSUER,
                    "aud": {
                        "wrong_audience": "wrong-client",
                        "alternate_claim_format": [CLIENT_ID],
                    }.get(failure, CLIENT_ID),
                    "sub": "opaque-subject",
                    "id": {
                        "unknown_account": OTHER_ID,
                        "manager": OTHER_ID,
                        "guest": OTHER_ID,
                        "alternate_claim_format": str(ADMIN_ID),
                    }.get(failure, ADMIN_ID),
                    "iat": now - 60,
                    "exp": now - 1 if failure == "expired_token" else now + 60,
                },
                signing_key,
                algorithm="RS256",
                headers={"kid": "test-key"},
            )
            return web.json_response({"id_token": id_token})

        async def jwks(_request):
            return web.json_response({"keys": [public_key]})

        provider = web.Application()
        provider.add_routes([web.post("/token", token), web.get("/keys", jwks)])
        async with TestServer(provider) as server:
            monkeypatch.setattr(telegram_login, "TOKEN_URL", server.make_url("/token"))
            monkeypatch.setattr(telegram_login, "JWKS_URL", server.make_url("/keys"))
            app = create_app(
                None,
                telegram_login=TelegramLogin(
                    CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, ADMIN_ID
                ),
            )
            async with TestClient(TestServer(app)) as client:
                page = await client.get("/")
                html = await page.text()
                assert "Войти через Telegram" in html
                assert 'href="/auth/telegram"' in html
                assert 'name="password"' not in html
                start = await client.get("/auth/telegram", allow_redirects=False)
                query = parse_qs(urlsplit(start.headers["Location"]).query)
                assert query["redirect_uri"] == [REDIRECT_URI]
                assert query["code_challenge_method"] == ["S256"]
                flow = start.cookies[FLOW_COOKIE]
                assert flow["secure"] and flow["httponly"] and flow["samesite"] == "Lax"

                state = (
                    "wrong-state" if failure == "invalid_state" else query["state"][0]
                )
                callback_query = urlencode({"code": "test-code", "state": state})
                callback = await client.get(
                    f"{CALLBACK_PATH}?{callback_query}",
                    cookies={}
                    if failure == "missing_cookie"
                    else {FLOW_COOKIE: flow.value},
                    allow_redirects=False,
                )
                assert callback.status == 303
                assert callback.headers["Location"] == target
                assert callback.cookies[FLOW_COOKIE]["max-age"] == "0"
                if failure in ("invalid_state", "missing_cookie"):
                    assert not exchanges
                else:
                    (payload,) = exchanges
                    assert payload["code"] == "test-code"
                    assert payload["redirect_uri"] == REDIRECT_URI
                    proof = sha256(payload["code_verifier"].encode()).digest()
                    assert query["code_challenge"] == [
                        urlsafe_b64encode(proof).decode().rstrip("=")
                    ]
                if target == "/":
                    session = callback.cookies[COOKIE]
                    assert session["secure"] and session["httponly"]
                    dashboard = await client.get("/", cookies={COOKIE: session.value})
                    assert dashboard.status == 200
                    html = await dashboard.text()
                    if failure == "guest":
                        list_leads.assert_awaited_once_with(telegram_user_id=OTHER_ID)
                        assert re.findall(r"<strong>(\d+)</strong>", html) == [
                            "2",
                            "1",
                            "0",
                            "1",
                            "0",
                        ]
                        response = await client.post(
                            EDIT_PATH, cookies={COOKIE: session.value}
                        )
                        assert response.status == 403
                        edit_lead.assert_not_awaited()
                    else:
                        list_leads.assert_awaited_once_with()
                    if failure == "manager":
                        assert re.findall(r"<strong>(\d+)</strong>", html) == [
                            "1", "1", "0", "0", "0",
                        ]
                        csrf = re.search(r'name="csrf" value="([^"]+)"', html)[1]
                        response = await client.post(
                            EDIT_PATH,
                            cookies={COOKIE: session.value},
                            data={
                                "csrf": csrf,
                                "category": "website",
                                "status": "in_progress",
                                "previous_category": "website",
                                "previous_status": "new",
                            },
                            allow_redirects=False,
                        )
                        assert response.status == 303
                        edit_lead.assert_awaited_once()
                    if failure in ("manager", "guest"):
                        assert 'id="activity-title"' not in html
                        users.bootstrap_admin.assert_not_awaited()
                        response = await client.post(
                            f"/users/{OTHER_ID}/manager",
                            cookies={COOKIE: session.value},
                            data={"action": "grant"},
                        )
                        assert response.status == 403
                        users.set_manager.assert_not_awaited()
                    else:
                        assert "<strong>" in html
                        assert html.count("<meter ") == 7
                        users.bootstrap_admin.assert_awaited_once_with(ADMIN_ID)

                    if failure is None:
                        settings = await client.get(
                            "/users", cookies={COOKIE: session.value}
                        )
                        assert settings.status == 200
                        settings_html = await settings.text()
                        assert "@client" in settings_html
                        owner_action = f'action="/users/{ADMIN_ID}/manager"'
                        assert owner_action not in settings_html
                        csrf = re.search(r'name="csrf" value="([^"]+)"', settings_html)[
                            1
                        ]
                        for action, enabled in (("grant", True), ("revoke", False)):
                            response = await client.post(
                                f"/users/{OTHER_ID}/manager",
                                cookies={COOKIE: session.value},
                                data={"csrf": csrf, "action": action},
                                allow_redirects=False,
                            )
                            assert response.headers["Location"] == "/users"
                            users.set_manager.assert_awaited_with(OTHER_ID, enabled)

                    users.permissions.return_value = frozenset()
                    revoked = await client.get(
                        "/", cookies={COOKIE: session.value}, allow_redirects=False
                    )
                    assert revoked.status == 303
                    assert revoked.headers["Location"] == "/?error=telegram-access"
                else:
                    assert COOKIE not in callback.cookies
                    list_leads.assert_not_awaited()

    asyncio.run(scenario())
