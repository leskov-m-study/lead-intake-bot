import os
import secrets
from base64 import b64encode, urlsafe_b64encode
from hashlib import sha256
from time import time
from urllib.parse import urlencode, urlsplit

import jwt
from aiohttp import ClientError, ClientSession, ClientTimeout

ISSUER = "https://oauth.telegram.org"
AUTHORIZE_URL = f"{ISSUER}/auth"
TOKEN_URL = f"{ISSUER}/token"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
CALLBACK_PATH = "/auth/telegram/callback"
FLOW_COOKIE = "__Host-lead_telegram_flow"
FLOW_SECONDS = 10 * 60
FLOW_ISSUER = "lead-intake-telegram-flow"


class TelegramLoginError(Exception):
    pass


class TelegramLogin:
    def __init__(
        self, client_id: str, secret: str, redirect_uri: str, admin_id: int | None
    ) -> None:
        redirect = urlsplit(redirect_uri)
        if (
            redirect.scheme != "https"
            or not redirect.hostname
            or redirect.username is not None
            or redirect.path != CALLBACK_PATH
            or redirect.query
            or redirect.fragment
        ):
            raise ValueError(
                f"WEB_TELEGRAM_REDIRECT_URI must be an HTTPS {CALLBACK_PATH} URL"
            )
        if not client_id.isascii() or not client_id.isdecimal() or not secret:
            raise ValueError(
                "Set the Telegram Login client ID and secret from BotFather"
            )
        if admin_id is not None and not 0 < admin_id < 2**63:
            raise ValueError(
                "WEB_TELEGRAM_ADMIN_ID must be a positive Telegram user ID"
            )

        self.client_id = client_id
        credentials = b64encode(f"{client_id}:{secret}".encode()).decode()
        self._authorization = f"Basic {credentials}"
        self.redirect_uri = redirect_uri
        self.origin = f"{redirect.scheme}://{redirect.netloc}"
        self.admin_id = admin_id
        self._flow_key = secrets.token_bytes(32)

    @classmethod
    def from_environment(cls) -> "TelegramLogin":
        client_id = os.getenv("WEB_TELEGRAM_CLIENT_ID", "").strip()
        secret = os.getenv("WEB_TELEGRAM_CLIENT_SECRET", "").strip()
        redirect_uri = os.getenv("WEB_TELEGRAM_REDIRECT_URI", "").strip()
        admin_id = (
            os.getenv("WEB_TELEGRAM_ADMIN_ID", "").strip()
            or os.getenv("WEB_TELEGRAM_ADMIN_IDS", "").strip()
        )
        if not all((client_id, secret, redirect_uri)):
            raise ValueError(
                "Set WEB_TELEGRAM_CLIENT_ID, WEB_TELEGRAM_CLIENT_SECRET "
                "and WEB_TELEGRAM_REDIRECT_URI"
            )
        if admin_id and (not admin_id.isascii() or not admin_id.isdecimal()):
            raise ValueError("WEB_TELEGRAM_ADMIN_ID must contain a single Telegram ID")
        return cls(client_id, secret, redirect_uri, int(admin_id) if admin_id else None)

    def start(self) -> tuple[str, str]:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(32)
        challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=")
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "scope": "openid profile",
                "state": state,
                "code_challenge": challenge.decode(),
                "code_challenge_method": "S256",
            }
        )
        flow = jwt.encode(
            {
                "iss": FLOW_ISSUER,
                "exp": int(time()) + FLOW_SECONDS,
                "state": state,
                "verifier": verifier,
            },
            self._flow_key,
            algorithm="HS256",
        )
        return f"{AUTHORIZE_URL}?{query}", flow

    async def finish(self, flow: str, state: str, code: str) -> int:
        stage = "browser session"
        try:
            attempt = jwt.decode(
                flow,
                self._flow_key,
                algorithms=["HS256"],
                issuer=FLOW_ISSUER,
                options={"require": ["iss", "exp", "state", "verifier"]},
            )
            if not secrets.compare_digest(attempt["state"].encode(), state.encode()):
                raise TelegramLoginError("state mismatch")
            stage = "code exchange"
            async with ClientSession(timeout=ClientTimeout(total=10)) as client:
                async with client.post(
                    TOKEN_URL,
                    headers={"Authorization": self._authorization},
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": self.redirect_uri,
                        "client_id": self.client_id,
                        "code_verifier": attempt["verifier"],
                    },
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        raise TelegramLoginError(
                            f"token endpoint HTTP {response.status}"
                        )
                    payload = await response.json()
                    oauth_error = payload.get("error")
                    if oauth_error in (
                        "invalid_client",
                        "invalid_grant",
                        "invalid_request",
                    ):
                        raise TelegramLoginError(f"token endpoint: {oauth_error}")
                    token = payload["id_token"]
                stage = "token header"
                header = jwt.get_unverified_header(token)
                if header.get("alg") != "RS256" or not header.get("kid"):
                    raise TelegramLoginError("unexpected signature algorithm or key ID")
                stage = "signing keys"
                async with client.get(JWKS_URL, allow_redirects=False) as response:
                    if response.status != 200:
                        raise TelegramLoginError(f"key endpoint HTTP {response.status}")
                    keys = jwt.PyJWKSet.from_dict(await response.json()).keys
            key = next(
                key
                for key in keys
                if key.key_id == header["kid"]
                and key.algorithm_name == "RS256"
                and key.public_key_use in (None, "sig")
            )
            stage = "token validation"
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=ISSUER,
                audience=self.client_id,
                options={"require": ["iss", "aud", "sub", "iat", "exp", "id"]},
            )
            if claims["aud"] not in (self.client_id, [self.client_id]):
                raise TelegramLoginError("unexpected token audience")
        except (
            AttributeError,
            ClientError,
            TimeoutError,
            jwt.PyJWTError,
            KeyError,
            TypeError,
            ValueError,
            StopIteration,
        ) as error:
            raise TelegramLoginError(f"{stage}: {type(error).__name__}") from error
        telegram_id = claims["id"]
        if (
            isinstance(telegram_id, str)
            and telegram_id.isascii()
            and telegram_id.isdecimal()
            and len(telegram_id) <= 19
        ):
            telegram_id = int(telegram_id)
        if type(telegram_id) is not int or not 0 < telegram_id < 2**63:
            raise TelegramLoginError("invalid Telegram user ID claim")
        return telegram_id
