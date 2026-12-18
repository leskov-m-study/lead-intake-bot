import asyncpg

from lead_intake.domain.lead import Category, Lead, MessageKind, Status
from lead_intake.infrastructure.persistence.postgres_attachments import (
    PostgresAttachmentRepository,
)
from lead_intake.infrastructure.persistence.postgres_drafts import (
    PostgresDraftRepository,
)
from lead_intake.infrastructure.persistence.postgres_lead_messages import (
    PostgresLeadMessageRepository,
)
from lead_intake.infrastructure.persistence.postgres_users import PostgresUserRepository

LEAD_WITH_ASSIGNEE = """
    SELECT leads.*,
           coalesce(assignee.display_name, '@' || assignee.username,
                    assignee.telegram_user_id::text) AS assignee_name
    FROM leads
    LEFT JOIN users AS assignee ON assignee.telegram_user_id=leads.assignee_id
"""


class PostgresLeadRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def add(self, lead: Lead) -> None:
        await self._connection.execute(
            """INSERT INTO leads (
                id, telegram_user_id, username, original_text, message_kind,
                category, status, created_at, voice_file_id, transcription,
                description, deadline, budget
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)""",
            lead.id,
            lead.telegram_user_id,
            lead.username,
            lead.original_text,
            lead.message_kind.value,
            lead.category.value,
            lead.status.value,
            lead.created_at,
            lead.voice_file_id,
            lead.transcription,
            lead.description,
            lead.deadline,
            lead.budget,
        )

    async def get(self, lead_id: str, *, for_update: bool = False) -> Lead | None:
        query = LEAD_WITH_ASSIGNEE + " WHERE leads.id=$1"
        if for_update:
            query += " FOR UPDATE OF leads"
        row = await self._connection.fetchrow(query, lead_id)
        return self._lead(row) if row else None

    async def list(
        self, status: Status | None = None, *, telegram_user_id: int | None = None
    ) -> list[Lead]:
        rows = await self._connection.fetch(
            LEAD_WITH_ASSIGNEE
            + """
            WHERE ($1::text IS NULL OR status = $1)
              AND ($2::bigint IS NULL OR leads.telegram_user_id = $2)
            ORDER BY created_at DESC""",
            status,
            telegram_user_id,
        )
        return [self._lead(row) for row in rows]

    async def assign(
        self, lead_id: str, manager_id: int, expected_assignee_id: int | None
    ) -> bool:
        return bool(
            await self._connection.fetchval(
                """UPDATE leads SET assignee_id=$2
            WHERE id=$1 AND assignee_id IS NOT DISTINCT FROM $3
            RETURNING true""",
                lead_id,
                manager_id,
                expected_assignee_id,
            )
        )

    async def update_details(
        self,
        lead_id: str,
        category: Category,
        status: Status,
        previous_category: Category,
        previous_status: Status,
        *,
        required_assignee_id: int | None = None,
    ) -> Lead | None:
        row = await self._connection.fetchrow(
            """UPDATE leads SET category=$1, status=$2
            WHERE id=$3 AND category=$4 AND status=$5
              AND ($6::bigint IS NULL OR assignee_id=$6)
            RETURNING *""",
            category.value,
            status.value,
            lead_id,
            previous_category.value,
            previous_status.value,
            required_assignee_id,
        )
        return self._lead(row) if row else None

    async def set_status(
        self, lead_id: str, status: Status
    ) -> tuple[Lead, Status] | None:
        row = await self._connection.fetchrow(
            """WITH matched AS (
                SELECT id, status FROM leads
                WHERE id = (
                    SELECT CASE WHEN count(*) = 1 THEN min(id) END
                    FROM leads WHERE $1 <> '' AND starts_with(id, $1)
                )
                FOR UPDATE
            )
            UPDATE leads SET status=$2
            FROM matched WHERE leads.id=matched.id
            RETURNING leads.*, matched.status AS previous_status""",
            lead_id,
            status.value,
        )
        return (self._lead(row), Status(row["previous_status"])) if row else None

    @staticmethod
    def _lead(row: asyncpg.Record) -> Lead:
        return Lead(
            id=row["id"],
            telegram_user_id=row["telegram_user_id"],
            username=row["username"],
            original_text=row["original_text"],
            message_kind=MessageKind(row["message_kind"]),
            category=Category(row["category"]),
            status=Status(row["status"]),
            created_at=row["created_at"],
            voice_file_id=row["voice_file_id"],
            transcription=row["transcription"],
            description=row["description"],
            deadline=row["deadline"],
            budget=row["budget"],
            assignee_id=row["assignee_id"],
            assignee_name=row.get("assignee_name"),
        )


class PostgresUnitOfWork:
    def __init__(self, database_url: str | None) -> None:
        self._database_url = database_url
        self.leads: PostgresLeadRepository
        self.users: PostgresUserRepository
        self.drafts: PostgresDraftRepository
        self.lead_messages: PostgresLeadMessageRepository
        self.attachments: PostgresAttachmentRepository
        self._transaction_open = False

    async def __aenter__(self) -> "PostgresUnitOfWork":
        self._connection = await asyncpg.connect(self._database_url, timeout=10)
        try:
            self._transaction = self._connection.transaction()
            await self._transaction.start()
        except BaseException:
            await self._connection.close()
            raise
        self._transaction_open = True
        self.leads = PostgresLeadRepository(self._connection)
        self.users = PostgresUserRepository(self._connection)
        self.drafts = PostgresDraftRepository(self._connection)
        self.lead_messages = PostgresLeadMessageRepository(self._connection)
        self.attachments = PostgresAttachmentRepository(self._connection)
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        try:
            await self.rollback()
        finally:
            await self._connection.close()

    async def commit(self) -> None:
        self._transaction_open = False
        await self._transaction.commit()

    async def rollback(self) -> None:
        if self._transaction_open:
            self._transaction_open = False
            await self._transaction.rollback()
