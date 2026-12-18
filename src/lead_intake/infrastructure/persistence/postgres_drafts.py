import json
from dataclasses import asdict

import asyncpg

from lead_intake.domain.lead import Category
from lead_intake.domain.lead_draft import DraftField, LeadDraft


class PostgresDraftRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def get(
        self, chat_id: int, user_id: int, *, for_update: bool = False
    ) -> LeadDraft | None:
        query = (
            "SELECT payload FROM lead_drafts WHERE chat_id=$1 AND telegram_user_id=$2"
        )
        if for_update:
            query += " FOR UPDATE"
        payload = await self._connection.fetchval(query, chat_id, user_id)
        if payload is None:
            return None
        data = json.loads(payload)
        if data["category"] is not None:
            data["category"] = Category(data["category"])
        if data["editing"] is not None:
            data["editing"] = DraftField(data["editing"])
        return LeadDraft(**data)

    async def save(
        self, chat_id: int, user_id: int, draft: LeadDraft, previous_token: str | None
    ) -> bool:
        document = asdict(draft)
        document.pop("attachments")  # Attachment metadata comes from its own table.
        payload = json.dumps(document, ensure_ascii=False)
        if previous_token is None:
            return bool(
                await self._connection.fetchval(
                    """INSERT INTO lead_drafts (chat_id, telegram_user_id, payload)
                VALUES ($1, $2, $3) ON CONFLICT DO NOTHING RETURNING true""",
                    chat_id,
                    user_id,
                    payload,
                )
            )
        return bool(
            await self._connection.fetchval(
                """UPDATE lead_drafts SET payload=$3
            WHERE chat_id=$1 AND telegram_user_id=$2 AND payload->>'token'=$4
            RETURNING true""",
                chat_id,
                user_id,
                payload,
                previous_token,
            )
        )

    async def delete(self, chat_id: int, user_id: int, token: str) -> bool:
        return bool(
            await self._connection.fetchval(
                """DELETE FROM lead_drafts
            WHERE chat_id=$1 AND telegram_user_id=$2 AND payload->>'token'=$3
            RETURNING true""",
                chat_id,
                user_id,
                token,
            )
        )
