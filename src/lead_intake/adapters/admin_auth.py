import secrets
from dataclasses import dataclass
from enum import StrEnum
from time import time

import jwt

SESSION_SECONDS = 8 * 60 * 60
TOKEN_ISSUER = "lead-intake-admin"
ALGORITHM = "HS256"


class Role(StrEnum):
    ADMIN = "admin"
    VIEWER = "viewer"


class Permission(StrEnum):
    READ_LEADS = "leads:read"
    EDIT_LEADS = "leads:edit"


ROLE_PERMISSIONS = {
    Role.ADMIN: frozenset({Permission.READ_LEADS, Permission.EDIT_LEADS}),
    Role.VIEWER: frozenset({Permission.READ_LEADS}),
}


@dataclass(frozen=True, slots=True)
class AdminSession:
    role: Role
    csrf: str
    token_id: str
    expires_at: int

    def allows(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]


class AdminAuth:
    def __init__(self, admin_password: str, viewer_password: str | None) -> None:
        if len(admin_password) < 8:
            raise ValueError("WEB_ADMIN_PASSWORD must contain at least 8 characters")
        self._passwords = {Role.ADMIN: admin_password.encode()}
        if viewer_password:
            if len(viewer_password) < 8 or viewer_password == admin_password:
                raise ValueError(
                    "WEB_VIEWER_PASSWORD must be distinct and at least 8 characters"
                )
            self._passwords[Role.VIEWER] = viewer_password.encode()
        self._key = secrets.token_bytes(32)
        self._revoked: dict[str, int] = {}

    def login(self, password: str) -> str | None:
        submitted = password.encode()
        role = None
        for candidate, expected in self._passwords.items():
            if secrets.compare_digest(submitted, expected):
                role = candidate
        if role is None:
            return None

        now = int(time())
        return jwt.encode(
            {
                "iss": TOKEN_ISSUER,
                "role": role.value,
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
                options={"require": ["iss", "role", "csrf", "jti", "iat", "exp"]},
            )
            role = Role(claims["role"])
        except (jwt.InvalidTokenError, ValueError):
            return None
        if role not in self._passwords or claims["jti"] in self._revoked:
            return None
        return AdminSession(role, claims["csrf"], claims["jti"], claims["exp"])

    def revoke(self, session: AdminSession) -> None:
        now = int(time())
        self._revoked = {
            token_id: expiry
            for token_id, expiry in self._revoked.items()
            if expiry > now
        }
        self._revoked[session.token_id] = session.expires_at
