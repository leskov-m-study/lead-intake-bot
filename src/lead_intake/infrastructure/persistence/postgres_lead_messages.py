from uuid import UUID

import asyncpg

from lead_intake.domain.access import Role
from lead_intake.domain.lead_message import LeadMessage


class PostgresLeadMessageRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def list(self, lead_id: str) -> list[LeadMessage]:
        rows = await self._connection.fetch(
            """SELECT author_id, author_username, author_role, body, created_at,
                      delivery_failed
            FROM lead_messages WHERE lead_id=$1 ORDER BY id""",
            lead_id,
        )
        return [
            LeadMessage(
                author_id=row["author_id"],
                author_username=row["author_username"],
                author_role=Role(row["author_role"]),
                body=row["body"],
                created_at=row["created_at"],
                delivery_failed=row["delivery_failed"],
            )
            for row in rows
        ]

    async def add(
        self, lead_id: str, author_id: int, role: Role, text: str, request_id: UUID
    ) -> int | None:
        return await self._connection.fetchval(
            """INSERT INTO lead_messages (
                lead_id, author_id, author_role, body, request_id, author_username
            ) VALUES (
                $1, $2, $3, $4, $5,
                (SELECT username FROM users WHERE telegram_user_id=$2)
            )
            ON CONFLICT (lead_id, author_id, request_id) DO NOTHING RETURNING id""",
            lead_id,
            author_id,
            role.value,
            text,
            request_id,
        )

    async def record_delivery(self, message_id: int, telegram_id: int | None) -> None:
        await self._connection.execute(
            """UPDATE lead_messages SET telegram_message_id=$2,
                                        delivery_failed=$2::bigint IS NULL
            WHERE id=$1""",
            message_id,
            telegram_id,
        )

    async def find_telegram_lead(self, user_id: int, reply_to_id: int) -> str | None:
        return await self._connection.fetchval(
            """SELECT lead_messages.lead_id
            FROM lead_messages JOIN leads ON leads.id=lead_messages.lead_id
            WHERE leads.telegram_user_id=$1 AND lead_messages.telegram_message_id=$2""",
            user_id,
            reply_to_id,
        )
