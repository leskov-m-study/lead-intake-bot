from uuid import UUID

import asyncpg

from lead_intake.domain.access import Role
from lead_intake.domain.lead_message import LeadMessage


class PostgresLeadMessageRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def list(self, lead_id: str) -> list[LeadMessage]:
        rows = await self._connection.fetch(
            """SELECT author_id, author_username, author_role, body, created_at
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
            )
            for row in rows
        ]

    async def add(
        self, lead_id: str, author_id: int, role: Role, text: str, request_id: UUID
    ) -> None:
        await self._connection.execute(
            """INSERT INTO lead_messages (
                lead_id, author_id, author_role, body, request_id, author_username
            ) VALUES (
                $1, $2, $3, $4, $5,
                (SELECT username FROM users WHERE telegram_user_id=$2)
            )
            ON CONFLICT (lead_id, author_id, request_id) DO NOTHING""",
            lead_id,
            author_id,
            role.value,
            text,
            request_id,
        )
