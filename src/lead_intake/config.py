import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True, slots=True)
class Settings:
    telegram_bot_token: str
    admin_ids: frozenset[int]
    database_url: str | None
    web_telegram_redirect_uri: str | None = None

    @classmethod
    def from_environment(cls) -> "Settings":
        token = os.environ["TELEGRAM_BOT_TOKEN"]
        admins = frozenset(
            int(value)
            for value in os.getenv("ADMIN_IDS", "").split(",")
            if value.strip()
        )
        return cls(
            telegram_bot_token=token,
            admin_ids=admins,
            database_url=os.getenv("DATABASE_URL"),
            web_telegram_redirect_uri=os.getenv("WEB_TELEGRAM_REDIRECT_URI") or None,
        )
