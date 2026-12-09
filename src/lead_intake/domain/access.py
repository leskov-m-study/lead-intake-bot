from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    MANAGER = "manager"
    GUEST = "guest"


class Permission(StrEnum):
    READ_LEADS = "leads:read"
    READ_OWN_LEADS = "leads:read:own"
    EDIT_LEADS = "leads:edit"
    READ_METRICS = "metrics:read"
    MANAGE_USERS = "users:manage"


@dataclass(frozen=True, slots=True)
class User:
    telegram_user_id: int
    username: str | None
    roles: frozenset[Role]
