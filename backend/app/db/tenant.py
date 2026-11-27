"""One database per customer.

The application resolves the customer from the signed-in session (never from
request input), looks up that customer's database name in the Licence
Registry, and opens a session against that database only. Engines are cached
per database so connection pools are reused.
"""
from __future__ import annotations

import asyncio
import re

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_DB_NAME = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_engines: dict[str, tuple[AsyncEngine, async_sessionmaker[AsyncSession]]] = {}
_lock = asyncio.Lock()


def valid_db_name(name: str) -> bool:
    return bool(_DB_NAME.match(name))


async def _get(database_name: str) -> async_sessionmaker[AsyncSession]:
    if not valid_db_name(database_name):
        raise ValueError("Invalid customer database name")
    hit = _engines.get(database_name)
    if hit:
        return hit[1]
    async with _lock:
        hit = _engines.get(database_name)
        if hit:
            return hit[1]
        s = get_settings()
        engine = create_async_engine(s.dsn(database_name), pool_size=s.db_pool_size, max_overflow=s.db_max_overflow, pool_pre_ping=True)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        _engines[database_name] = (engine, maker)
        return maker


async def tenant_session(database_name: str) -> AsyncSession:
    maker = await _get(database_name)
    return maker()


async def dispose_tenants() -> None:
    for engine, _ in list(_engines.values()):
        await engine.dispose()
    _engines.clear()
