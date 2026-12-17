from uuid import UUID

import asyncpg

from lead_intake.domain.attachment import Attachment, AttachmentUpload


class PostgresAttachmentRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def list_draft(self, chat_id: int, user_id: int) -> tuple[Attachment, ...]:
        rows = await self._connection.fetch(
            """SELECT id, name, media_type, size FROM lead_attachments
            WHERE draft_chat_id=$1 AND draft_user_id=$2 ORDER BY position""",
            chat_id,
            user_id,
        )
        return tuple(self._metadata(row) for row in rows)

    async def add(self, chat_id: int, user_id: int, upload: AttachmentUpload) -> None:
        item = upload.attachment
        await self._connection.execute(
            """INSERT INTO lead_attachments
            (id, name, media_type, size, content, draft_chat_id, draft_user_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)""",
            item.id,
            item.name,
            item.media_type,
            item.size,
            upload.content,
            chat_id,
            user_id,
        )

    async def remove(self, chat_id: int, user_id: int, attachment_id: UUID) -> None:
        await self._connection.execute(
            """DELETE FROM lead_attachments
            WHERE draft_chat_id=$1 AND draft_user_id=$2 AND id=$3""",
            chat_id,
            user_id,
            attachment_id,
        )

    async def confirm(self, chat_id: int, user_id: int, lead_id: str) -> None:
        await self._connection.execute(
            """UPDATE lead_attachments
            SET lead_id=$3, draft_chat_id=NULL, draft_user_id=NULL
            WHERE draft_chat_id=$1 AND draft_user_id=$2""",
            chat_id,
            user_id,
            lead_id,
        )

    async def list_lead(self, lead_id: str) -> list[Attachment]:
        return (await self.list_leads([lead_id])).get(lead_id, [])

    async def list_leads(self, lead_ids: list[str]) -> dict[str, list[Attachment]]:
        rows = await self._connection.fetch(
            """SELECT lead_id, id, name, media_type, size FROM lead_attachments
            WHERE lead_id = ANY($1::text[]) ORDER BY lead_id, position""",
            lead_ids,
        )
        result: dict[str, list[Attachment]] = {}
        for row in rows:
            result.setdefault(row["lead_id"], []).append(self._metadata(row))
        return result

    async def get_lead(self, lead_id: str, attachment_id: UUID) -> Attachment | None:
        row = await self._connection.fetchrow(
            """SELECT id, name, media_type, size FROM lead_attachments
            WHERE lead_id=$1 AND id=$2""",
            lead_id,
            attachment_id,
        )
        return self._metadata(row) if row is not None else None

    async def read_lead(
        self, lead_id: str, attachment_id: UUID, start: int, end: int
    ) -> bytes | None:
        return await self._connection.fetchval(
            """SELECT substring(content FROM $3 FOR $4) FROM lead_attachments
            WHERE lead_id=$1 AND id=$2""",
            lead_id,
            attachment_id,
            start + 1,
            end - start,
        )

    @staticmethod
    def _metadata(row: asyncpg.Record) -> Attachment:
        return Attachment(row["id"], row["name"], row["media_type"], row["size"])
