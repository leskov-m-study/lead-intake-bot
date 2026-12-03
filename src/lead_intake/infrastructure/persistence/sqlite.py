from datetime import datetime

import aiosqlite

from lead_intake.domain.lead import Category, Lead, MessageKind, Status


class SqliteLeadRepository:
    def __init__(self, connection: aiosqlite.Connection) -> None:
        self._connection = connection
        self._connection.row_factory = aiosqlite.Row

    async def add(self, lead: Lead) -> None:
        await self._connection.execute(
            "INSERT INTO leads VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                lead.id,
                lead.telegram_user_id,
                lead.username,
                lead.original_text,
                lead.message_kind,
                lead.category.value,
                lead.status.value,
                lead.created_at.isoformat(),
                lead.voice_file_id,
                lead.transcription,
            ),
        )

    async def list(self, status: Status | None = None) -> list[Lead]:
        query = "SELECT * FROM leads"
        args: tuple[str, ...] = ()
        if status is not None:
            query += " WHERE status=?"
            args = (status.value,)
        query += " ORDER BY created_at DESC"
        async with self._connection.execute(query, args) as cursor:
            return [self._lead(row) for row in await cursor.fetchall()]

    async def set_status(self, lead_id: str, status: Status) -> Lead | None:
        async with self._connection.execute(
            "SELECT * FROM leads WHERE substr(id, 1, ?) = ?",
            (len(lead_id), lead_id),
        ) as cursor:
            rows = await cursor.fetchall()
        if len(rows) != 1:
            return None
        full_id = rows[0]["id"]
        await self._connection.execute(
            "UPDATE leads SET status=? WHERE id=?", (status.value, full_id)
        )
        async with self._connection.execute(
            "SELECT * FROM leads WHERE id=?", (full_id,)
        ) as cursor:
            row = await cursor.fetchone()
        return self._lead(row) if row else None

    @staticmethod
    def _lead(row: aiosqlite.Row) -> Lead:
        return Lead(
            id=row["id"],
            telegram_user_id=row["telegram_user_id"],
            username=row["username"],
            original_text=row["original_text"],
            message_kind=MessageKind(row["message_kind"]),
            category=Category(row["category"]),
            status=Status(row["status"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            voice_file_id=row["voice_file_id"],
            transcription=row["transcription"],
        )


class SqliteUnitOfWork:
    def __init__(self, path: str) -> None:
        self._path = path
        self._connection: aiosqlite.Connection | None = None
        self.leads: SqliteLeadRepository

    async def __aenter__(self) -> "SqliteUnitOfWork":
        self._connection = await aiosqlite.connect(self._path)
        self.leads = SqliteLeadRepository(self._connection)
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if exc_type is not None:
            await self.rollback()
        if self._connection is not None:
            await self._connection.close()

    async def commit(self) -> None:
        if self._connection is not None:
            await self._connection.commit()

    async def rollback(self) -> None:
        if self._connection is not None:
            await self._connection.rollback()


async def initialize_database(path: str) -> None:
    async with aiosqlite.connect(path) as connection:
        await connection.execute(
            """CREATE TABLE IF NOT EXISTS leads (
                id TEXT PRIMARY KEY,
                telegram_user_id INTEGER NOT NULL,
                username TEXT,
                original_text TEXT NOT NULL,
                message_kind TEXT NOT NULL,
                category TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                voice_file_id TEXT,
                transcription TEXT
            )"""
        )
        await connection.commit()
