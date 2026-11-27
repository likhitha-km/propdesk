"""In-app notifications (the only delivery channel in the MVP).

Every notification has a dedupe key per recipient, so repeated checks (SLA
monitor, sentiment re-scoring) can never send the same alert twice.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx, get_ctx
from app.models import Notification, Role, Ticket, User, UserProperty

router = APIRouter(prefix="/notifications", tags=["notifications"])


async def notify(db: AsyncSession, user_ids: list[int] | set[int], kind: str, title: str, body: str = "", *,
                 ticket_id: int | None = None, severity: str = "info", dedupe: str) -> int:
    ids = sorted({u for u in user_ids if u})
    if not ids:
        return 0
    rows = [{"user_id": u, "ticket_id": ticket_id, "kind": kind, "severity": severity, "title": title[:200], "body": body[:500],
             "dedupe_key": dedupe[:120]} for u in ids]
    res = await db.execute(insert(Notification).values(rows).on_conflict_do_nothing(constraint="notifications_dedupe"))
    return res.rowcount or 0


async def users_with_permission(db: AsyncSession, property_id: int, permission: str, *, org_wide_only: bool = False) -> list[int]:
    """Active users whose role has `permission` and who can access `property_id`."""
    q = (select(User.id).join(Role, Role.id == User.role_id)
         .where(User.active.is_(True), Role.permissions.any(permission)))
    if org_wide_only:
        q = q.where(Role.property_scope == "all")
    else:
        q = q.outerjoin(UserProperty, (UserProperty.user_id == User.id) & (UserProperty.property_id == property_id)) \
             .where(or_(Role.property_scope == "all", UserProperty.property_id.is_not(None)))
    return list((await db.scalars(q)).all())


async def managers_for(db: AsyncSession, property_id: int) -> list[int]:
    return await users_with_permission(db, property_id, "alerts.escalations")


class ReadBody(BaseModel):
    ids: list[int] = []
    all: bool = False


@router.get("")
async def list_notifications(unread_only: bool = False, limit: int = 30, ctx: Ctx = Depends(get_ctx)):
    limit = max(1, min(limit, 100))
    q = (select(Notification, Ticket.number).outerjoin(Ticket, Ticket.id == Notification.ticket_id)
         .where(Notification.user_id == ctx.actor.user_id))
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = (await ctx.db.execute(q.order_by(Notification.created_at.desc()).limit(limit))).all()
    unread = await ctx.db.scalar(select(func.count()).select_from(Notification)
                                 .where(Notification.user_id == ctx.actor.user_id, Notification.read_at.is_(None)))
    return {"unread": unread or 0, "items": [{
        "id": n.id, "kind": n.kind, "severity": n.severity, "title": n.title, "body": n.body, "ticket_number": num,
        "read": n.read_at is not None, "created_at": n.created_at} for n, num in rows]}


@router.post("/read")
async def mark_read(body: ReadBody, ctx: Ctx = Depends(get_ctx)):
    q = update(Notification).where(Notification.user_id == ctx.actor.user_id, Notification.read_at.is_(None))
    if not body.all:
        if not body.ids:
            return {"updated": 0}
        q = q.where(Notification.id.in_(body.ids[:200]))
    res = await ctx.db.execute(q.values(read_at=datetime.now(timezone.utc)))
    await ctx.db.commit()
    return {"updated": res.rowcount}
