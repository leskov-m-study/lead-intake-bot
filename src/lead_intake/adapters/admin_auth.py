import secrets
from dataclasses import dataclass
from time import time

import jwt

SESSION_SECONDS = 8 * 60 * 60
TOKEN_ISSUER = "lead-intake-admin"
ALGORITHM = "HS256"


@dataclass(frozen=True, slots=True)
class AdminSession:
    telegram_user_id: int
    csrf: str
    token_id: str
    expires_at: int


class AdminAuth:
    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self._revoked: dict[str, int] = {}

    def login_telegram(self, telegram_user_id: int) -> str:
        now = int(time())
        return jwt.encode(
            {
                "iss": TOKEN_ISSUER,
                "telegram_user_id": telegram_user_id,
                "csrf": secrets.token_urlsafe(32),
                "jti": secrets.token_urlsafe(32),
                "iat": now,
                "exp": now + SESSION_SECONDS,
            },
            self._key,
            algorithm=ALGORITHM,
        )

    def session(self, token: str) -> AdminSession | None:
        if not token:
            return None
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                issuer=TOKEN_ISSUER,
                options={
                    "require": ["iss", "telegram_user_id", "csrf", "jti", "iat", "exp"],
                },
            )
        except jwt.InvalidTokenError:
            return None
        telegram_user_id = claims["telegram_user_id"]
        if type(telegram_user_id) is not int or not 0 < telegram_user_id < 2**63:
            return None
        if claims["jti"] in self._revoked:
            return None
        return AdminSession(
            telegram_user_id,
            claims["csrf"],
            claims["jti"],
            claims["exp"],
        )

    def revoke(self, session: AdminSession) -> None:
        now = int(time())
        self._revoked = {
            token_id: expiry
            for token_id, expiry in self._revoked.items()
            if expiry > now
        }
        self._revoked[session.token_id] = session.expires_at
