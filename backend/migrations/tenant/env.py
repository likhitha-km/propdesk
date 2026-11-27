"""Runs against ONE customer database, named with:  -x db=<database_name>"""
import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.db.tenant import valid_db_name
from app.models import Base

target_metadata = Base.metadata
db_name = context.get_x_argument(as_dictionary=True).get("db", "")
if not valid_db_name(db_name):
    raise SystemExit("Pass the customer database with -x db=<name>")


def _run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    engine = create_async_engine(get_settings().dsn(db_name))
    async with engine.connect() as conn:
        await conn.run_sync(_run)
    await engine.dispose()


asyncio.run(main())
