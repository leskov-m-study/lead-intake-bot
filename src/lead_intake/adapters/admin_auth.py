import secrets
from dataclasses import dataclass
from enum import StrEnum
from time import time

import jwt

from lead_intake.domain.access import Permission

SESSION_SECONDS = 8 * 60 * 60
TOKEN_ISSUER = "lead-intake-admin"
ALGORITHM = "HS256"


class Role(StrEnum):
    ADMIN = "admin"
    VIEWER = "viewer"


PASSWORD_PERMISSIONS = {
    Role.ADMIN: frozenset(Permission) - {Permission.MANAGE_USERS},
    Role.VIEWER: frozenset({Permission.READ_LEADS}),
}


@dataclass(frozen=True, slots=True)
class AdminSession:
    role: Role | None
    csrf: str
    token_id: str
    expires_at: int
    telegram_user_id: int | None = None

    @property
    def password_permissions(self) -> frozenset[Permission]:
        return PASSWORD_PERMISSIONS[self.role] if self.role is not None else frozenset()


class AdminAuth:
    def __init__(self, admin_password: str | None, viewer_password: str | None) -> None:
        if admin_password is not None and len(admin_password) < 8:
            raise ValueError("WEB_ADMIN_PASSWORD must contain at least 8 characters")
        self._passwords: dict[Role, bytes] = {}
        if admin_password is not None:
            self._passwords[Role.ADMIN] = admin_password.encode()
        if viewer_password:
            if len(viewer_password) < 8 or viewer_password == admin_password:
                raise ValueError(
                    "WEB_VIEWER_PASSWORD must be distinct and at least 8 characters"
                )
            self._passwords[Role.VIEWER] = viewer_password.encode()
        self._key = secrets.token_bytes(32)
        self._revoked: dict[str, int] = {}

    @property
    def password_enabled(self) -> bool:
        return bool(self._passwords)

    def login(self, password: str) -> str | None:
        submitted = password.encode()
        role = None
        for candidate, expected in self._passwords.items():
            if secrets.compare_digest(submitted, expected):
                role = candidate
        if role is None:
            return None
        return self._issue_session(role)

    def login_telegram(self, telegram_user_id: int) -> str:
        return self._issue_session(None, telegram_user_id)

    def _issue_session(
        self, role: Role | None, telegram_user_id: int | None = None
    ) -> str:
        now = int(time())
        return jwt.encode(
            {
                "iss": TOKEN_ISSUER,
                "role": role,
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
                    "require": ["iss", "csrf", "jti", "iat", "exp"],
                },
            )
            telegram_user_id = claims.get("telegram_user_id")
            role = Role(claims.get("role")) if telegram_user_id is None else None
        except (jwt.InvalidTokenError, ValueError):
            return None
        if claims["jti"] in self._revoked:
            return None
        return AdminSession(
            role,
            claims["csrf"],
            claims["jti"],
            claims["exp"],
            telegram_user_id,
        )

    def revoke(self, session: AdminSession) -> None:
        now = int(time())
        self._revoked = {
            token_id: expiry
            for token_id, expiry in self._revoked.items()
            if expiry > now
        }
        self._revoked[session.token_id] = session.expires_at
