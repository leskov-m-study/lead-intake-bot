import asyncio
import logging
import os

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import Connection, pool, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine

from lead_intake.infrastructure.persistence.schema import metadata

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")

raw_url = os.getenv("DATABASE_URL")
url = (
    make_url(raw_url).set(drivername="postgresql+asyncpg")
    if raw_url
    else URL.create("postgresql+asyncpg")
)


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        connection.execute(text(
            "SELECT pg_advisory_xact_lock(hashtext('lead_intake.schema'))"
        ))
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
