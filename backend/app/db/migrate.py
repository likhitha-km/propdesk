"""Schema migrations for the registry and every customer database, plus provisioning."""
from __future__ import annotations

import asyncio
from pathlib import Path

import asyncpg
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.config import BACKEND_DIR, get_settings
from app.db.registry import Customer, registry_session
from app.db.tenant import valid_db_name


def _cfg(name: str, db: str | None = None) -> Config:
    cfg = Config(str(Path(BACKEND_DIR) / "alembic.ini"), ini_section=name)
    cfg.set_main_option("script_location", str(Path(BACKEND_DIR) / "migrations" / name))
    if db:
        cfg.cmd_opts = type("Opts", (), {"x": [f"db={db}"]})()
    return cfg


def _upgrade(name: str, db: str | None = None) -> None:
    command.upgrade(_cfg(name, db), "head")


async def upgrade_registry() -> None:
    await asyncio.to_thread(_upgrade, "registry")


async def upgrade_customer(database_name: str) -> None:
    if not valid_db_name(database_name):
        raise ValueError("Invalid customer database name")
    await asyncio.to_thread(_upgrade, "tenant", database_name)


async def upgrade_all() -> list[str]:
    await upgrade_registry()
    async with registry_session() as s:
        dbs = (await s.scalars(select(Customer.database_name))).all()
    for db in dbs:
        await upgrade_customer(db)
    return list(dbs)


async def _admin_conn() -> asyncpg.Connection:
    s = get_settings()
    return await asyncpg.connect(host=s.db_host, port=s.db_port, user=s.db_user, password=s.db_password, database="postgres")


async def database_exists(name: str) -> bool:
    conn = await _admin_conn()
    try:
        return bool(await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name))
    finally:
        await conn.close()


async def create_database(name: str) -> None:
    """Creates an empty database. The name is validated against a strict pattern before use in DDL."""
    if not valid_db_name(name):
        raise ValueError("Invalid database name")
    if await database_exists(name):
        return
    conn = await _admin_conn()
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


async def drop_database(name: str) -> None:
    """Test helper only."""
    if not valid_db_name(name):
        raise ValueError("Invalid database name")
    conn = await _admin_conn()
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()
