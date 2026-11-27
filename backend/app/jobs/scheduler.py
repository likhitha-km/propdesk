"""Background jobs (APScheduler inside the API process; no extra infrastructure).

* Monitor (every PROPDESK_SLA_CHECK_INTERVAL_S): SLA breaches / approaching alerts / escalation,
  availability that has reached its end time, analysis retries, auto-close of resolved tickets.
* Reports (every 15 min): creates the previous day's and month's reports once the
  customer's local report hour has passed.

Each job runs per customer database under a Postgres advisory lock, so several API
instances can run side by side without doing the same work twice.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select, text, update

from app.config import get_settings
from app.core import cache
from app.core.deps import licence_status
from app.db.registry import Customer, registry_session
from app.db.tenant import tenant_session
from app.models import OrgSettings, Ticket, User

log = logging.getLogger("propdesk.jobs")
_scheduler: AsyncIOScheduler | None = None


async def _customers() -> list[Customer]:
    async with registry_session() as reg:
        rows = (await reg.scalars(select(Customer).where(Customer.status == "active"))).all()
    out = []
    for c in rows:
        _, lic = await licence_status(c.id)
        if lic.get("valid"):
            out.append((c, lic))
    return out


async def _locked(db, name: str) -> bool:
    return bool(await db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": name}))


async def monitor_customer(c: Customer, lic: dict, now: datetime | None = None) -> dict:
    from app.modules import sla
    from app.modules.ai.service import enrich_ticket
    from app.modules.tickets.common import add_event

    now = now or datetime.now(timezone.utc)
    async with await tenant_session(c.database_name) as db:
        if not await _locked(db, "monitor"):
            return {}
        restored = (await db.execute(update(User).where(User.availability != "available", User.availability_until.is_not(None),
                                                        User.availability_until <= now)
                                     .values(availability="available", availability_until=None, availability_note=""))).rowcount
        settings = await db.get(OrgSettings, 1)
        closed = 0
        if settings and settings.auto_close_after_days:
            cutoff = now - timedelta(days=settings.auto_close_after_days)
            for t in (await db.scalars(select(Ticket).where(Ticket.status == "resolved", Ticket.resolved_at <= cutoff,
                                                            Ticket.is_imported.is_(False)).with_for_update(skip_locked=True))).all():
                t.status, t.closed_at = "closed", now
                add_event(db, t, "closed", "system", f"Closed automatically {settings.auto_close_after_days} days after resolution")
                closed += 1
        counts = await sla.run_checks(db, now)  # commits
        pending = (await db.scalars(select(Ticket.id).where(Ticket.analysis_status == "pending", Ticket.created_at <= now - timedelta(minutes=2))
                                    .limit(50))).all()
    for tid in pending:
        await enrich_ticket(c.database_name, c.id, tid, "ai" in lic.get("modules", []))
    if any(counts.values()) or restored or closed or pending:
        await cache.bump_version(c.id)
    return {**counts, "availability_restored": restored, "auto_closed": closed, "analysis_retried": len(pending)}


async def monitor_all() -> None:
    for c, lic in await _customers():
        try:
            await monitor_customer(c, lic)
        except Exception as e:  # noqa: BLE001 - one customer's problem must not stop the others
            log.exception("Monitor failed for %s: %s", c.id, e)


async def reports_customer(c: Customer, lic: dict, now: datetime | None = None) -> list[str]:
    from app.modules.reports import scheduled_reports
    if "reports" not in lic.get("modules", []):
        return []
    now = now or datetime.now(timezone.utc)
    if now.astimezone(ZoneInfo(c.timezone)).hour < get_settings().report_hour_local:
        return []
    async with await tenant_session(c.database_name) as db:
        if not await _locked(db, "reports"):
            return []
        return await scheduled_reports(db, c.timezone, now)


async def reports_all() -> None:
    for c, lic in await _customers():
        try:
            made = await reports_customer(c, lic)
            if made:
                log.info("Reports created for %s: %s", c.id, ", ".join(made))
        except Exception as e:  # noqa: BLE001
            log.exception("Report generation failed for %s: %s", c.id, e)


def start() -> None:
    global _scheduler
    s = get_settings()
    if not s.scheduler_enabled or _scheduler:
        return
    _scheduler = AsyncIOScheduler(timezone="UTC")
    _scheduler.add_job(monitor_all, "interval", seconds=s.sla_check_interval_s, id="monitor", max_instances=1, coalesce=True,
                       next_run_time=datetime.now(timezone.utc) + timedelta(seconds=10))
    _scheduler.add_job(reports_all, "interval", minutes=15, id="reports", max_instances=1, coalesce=True,
                       next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30))
    _scheduler.start()


def stop() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
    _scheduler = None
