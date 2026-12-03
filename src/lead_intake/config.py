import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True, slots=True)
class Settings:
    telegram_bot_token: str
    admin_ids: frozenset[int]
    database_path: str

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
            database_path=os.getenv("DATABASE_PATH", "data/leads.sqlite3"),
        )
