"""Test environment: separate registry + customer databases (propdesk_test_*), Redis db 15, no scheduler."""
import os

os.environ.update({"PROPDESK_REGISTRY_DB": "propdesk_test_registry", "PROPDESK_CUSTOMER_DB_PREFIX": "propdesk_test_",
                   "PROPDESK_SCHEDULER_ENABLED": "false", "PROPDESK_REDIS_URL": "redis://localhost:6379/15", "PROPDESK_ENV": "test"})

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.db import migrate  # noqa: E402
from app.db.registry import dispose_registry  # noqa: E402
from app.db.tenant import dispose_tenants, tenant_session  # noqa: E402
from app.main import app  # noqa: E402

PASSWORD = "PropDesk@2026"
SAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "..", "Sample_Tickets.csv")


def db(cid: str) -> str:
    return f"propdesk_test_{cid}"


@pytest.fixture(scope="session", autouse=True)
async def seeded():
    import redis.asyncio as r
    await r.from_url("redis://localhost:6379/15").flushdb()
    for name in ("lakeview", "harbourline", "skyline"):
        await migrate.drop_database(db(name))
    await migrate.drop_database("propdesk_test_registry")
    from scripts.demo_seed import seed
    await seed()
    from app.modules import migration
    from app.models import Property
    from app.modules.ai.service import analyse_imported, train_org_model
    data = open(SAMPLE, "rb").read()
    async with await tenant_session(db("lakeview")) as s:
        prop = await s.scalar(select(Property).where(Property.code == "SOR"))
        res = migration.Resolver("Asia/Kolkata")
        await res.load(s, prop.id)
        results = migration.validate_rows(migration.read_rows("Sample_Tickets.csv", data), res)
        await migration.import_results(s, prop.id, results, None, "Sample_Tickets.csv")
        await train_org_model(s)
        await s.commit()
    await analyse_imported(db("lakeview"), "lakeview")
    yield
    await dispose_tenants()
    await dispose_registry()


async def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def login(email: str, password: str = PASSWORD) -> httpx.AsyncClient:
    c = await client()
    r = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = c.cookies.get("pd_csrf")
    return c
