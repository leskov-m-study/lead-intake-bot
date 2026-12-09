import asyncpg

from lead_intake.domain.access import Permission, Role, User


class PostgresUserRepository:
    def __init__(self, connection: asyncpg.Connection) -> None:
        self._connection = connection

    async def permissions(self, telegram_user_id: int) -> frozenset[Permission]:
        names = await self._connection.fetchval(
            """SELECT array_agg(DISTINCT role_permissions.permission_name)
            FROM user_roles
            JOIN role_permissions USING (role_name)
            WHERE telegram_user_id = $1""",
            telegram_user_id,
        )
        return frozenset(
            permission for permission in Permission if permission in (names or ())
        )

    async def register(self, telegram_user_id: int, username: str | None) -> None:
        await self._connection.execute(
            """INSERT INTO users (telegram_user_id, username) VALUES ($1, $2)
            ON CONFLICT (telegram_user_id)
            DO UPDATE SET username = EXCLUDED.username""",
            telegram_user_id,
            username,
        )
        await self._connection.execute(
            """INSERT INTO user_roles (telegram_user_id, role_name)
            VALUES ($1, $2) ON CONFLICT DO NOTHING""",
            telegram_user_id,
            Role.GUEST,
        )

    async def bootstrap_admin(self, telegram_user_id: int) -> None:
        await self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtext('lead_intake.admin'))"
        )
        if (
            await self._connection.fetchval(
                "SELECT telegram_user_id FROM user_roles WHERE role_name = $1",
                Role.ADMIN,
            )
            is not None
        ):
            return
        await self._connection.execute(
            """INSERT INTO users (telegram_user_id) VALUES ($1)
            ON CONFLICT DO NOTHING""",
            telegram_user_id,
        )
        await self._connection.execute(
            """INSERT INTO user_roles (telegram_user_id, role_name)
            VALUES ($1, $2) ON CONFLICT DO NOTHING""",
            telegram_user_id,
            Role.ADMIN,
        )

    async def list(self) -> list[User]:
        rows = await self._connection.fetch(
            """SELECT users.telegram_user_id, users.username,
                   array_agg(user_roles.role_name)
                       FILTER (WHERE user_roles.role_name IS NOT NULL) AS role_names
            FROM users LEFT JOIN user_roles USING (telegram_user_id)
            GROUP BY users.telegram_user_id
            ORDER BY users.telegram_user_id"""
        )
        return [
            User(
                row["telegram_user_id"],
                row["username"],
                frozenset(Role(name) for name in row["role_names"] or ()),
            )
            for row in rows
        ]

    async def set_manager(self, telegram_user_id: int, enabled: bool) -> bool:
        is_guest = await self._connection.fetchval(
            """SELECT count(*) FILTER (WHERE role_name = $2) = 1
                  AND count(*) FILTER (WHERE role_name = $3) = 0
            FROM user_roles WHERE telegram_user_id = $1""",
            telegram_user_id,
            Role.GUEST,
            Role.ADMIN,
        )
        if not is_guest:
            return False
        if enabled:
            await self._connection.execute(
                """INSERT INTO user_roles (telegram_user_id, role_name)
                VALUES ($1, $2) ON CONFLICT DO NOTHING""",
                telegram_user_id,
                Role.MANAGER,
            )
        else:
            await self._connection.execute(
                "DELETE FROM user_roles WHERE telegram_user_id = $1 AND role_name = $2",
                telegram_user_id,
                Role.MANAGER,
            )
        return True
