"""Ticket API: log calls, search, view, work, assign, correct, close.

Every query applies `ticket_visibility(actor)`; tickets outside the actor's
properties (or, for staff without "see every ticket", outside their own work)
are reported as not found.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core import cache
from app.core.deps import Ctx, audit, get_ctx, ticket_visibility
from app.core.errors import AppError, conflict, forbidden, id_list, invalid, not_found, word_list
from app.models import (ACTIVE_STATUSES, PRIORITIES, AiPrediction, Category, CommonArea, DeclineReason, Lease, OrgSettings, Property,
                        Resident, Ticket, TicketAssignment, TicketComment, TicketEvent, Unit, User, UserProperty)
from app.modules import sla
from app.modules.ai import service as ai
from app.modules.allocation import apply_plan, plan_allocation
from app.modules.notifications import managers_for, notify
from app.modules.tickets.common import CHANNELS, STATUS_LABEL, add_event, next_number

router = APIRouter(tags=["tickets"])

Cat, Sub = aliased(Category), aliased(Category)
Assignee = aliased(User)


def _ai_licensed(ctx: Ctx) -> bool:
    return "ai" in ctx.actor.customer.licence.get("modules", [])


async def _changed(ctx: Ctx) -> None:
    await cache.bump_version(ctx.actor.customer.id)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class TicketCreate(BaseModel):
    property_id: int
    unit_id: int | None = None
    common_area_id: int | None = None
    resident_id: int | None = None
    lease_id: int | None = None
    caller_name: str = Field(default="", max_length=160)
    caller_phone: str = Field(default="", max_length=40)
    channel: str = "Phone call"
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=5000)
    category_id: int | None = None
    subcategory_id: int | None = None
    priority: str | None = None

    @field_validator("subject", "description", "caller_name", "caller_phone")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()


class TicketUpdate(BaseModel):
    subject: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, min_length=10, max_length=5000)
    caller_name: str | None = Field(default=None, max_length=160)
    caller_phone: str | None = Field(default=None, max_length=40)
    channel: str | None = None
    unit_id: int | None = None
    common_area_id: int | None = None
    resident_id: int | None = None
    lease_id: int | None = None
    clear_links: list[str] = Field(default_factory=list)


class ActionIn(BaseModel):
    action: str  # start | take | hold | resume | resolve | close | reopen | cancel | duplicate
    note: str = Field(default="", max_length=5000)
    duplicate_of: str | None = Field(default=None, max_length=24)
    rating: int | None = Field(default=None, ge=1, le=5)


class CommentIn(BaseModel):
    kind: str = "reply"  # reply | note
    body: str = Field(min_length=2, max_length=5000)


class AssignIn(BaseModel):
    assignee_id: int | None
    backup_id: int | None = None
    note: str = Field(default="", max_length=500)


class DeclineIn(BaseModel):
    reason_id: int | None = None
    explanation: str = Field(default="", max_length=500)


class ClassifyIn(BaseModel):
    category_id: int
    subcategory_id: int | None = None
    priority: str
    note: str = Field(default="", max_length=500)
    reallocate: bool = False


class PreviewIn(BaseModel):
    text: str = Field(min_length=3, max_length=5000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _can_work(ctx: Ctx, t: Ticket) -> bool:
    a = ctx.actor
    return a.can("tickets.edit") or (a.can("tickets.work") and t.assignee_id == a.user_id)


async def _ticket(ctx: Ctx, number: str, lock: bool = False) -> Ticket:
    q = select(Ticket).where(Ticket.number == number.upper(), ticket_visibility(ctx.actor))
    if lock:
        q = q.with_for_update()
    t = await ctx.db.scalar(q)
    if not t:
        raise not_found("Ticket")
    return t


async def _validate_category(db: AsyncSession, category_id: int | None, subcategory_id: int | None) -> None:
    if category_id is None:
        if subcategory_id is not None:
            raise invalid("Choose a category for the sub-category.")
        return
    cat = await db.get(Category, category_id)
    if not cat or cat.parent_id is not None or not cat.active:
        raise invalid("Choose a valid category.")
    if subcategory_id is not None:
        sub = await db.get(Category, subcategory_id)
        if not sub or sub.parent_id != category_id or not sub.active:
            raise invalid("The sub-category does not belong to the chosen category.")


async def _link_records(db: AsyncSession, property_id: int, unit_id, common_area_id, resident_id, lease_id) -> dict:
    """Validates that every linked record belongs to the ticket's property and fills the lease where it can."""
    out = {"unit_id": unit_id, "common_area_id": common_area_id, "resident_id": resident_id, "lease_id": lease_id}
    if unit_id is not None:
        u = await db.get(Unit, unit_id)
        if not u or u.property_id != property_id:
            raise invalid("The unit does not belong to this property.")
    if common_area_id is not None:
        c = await db.get(CommonArea, common_area_id)
        if not c or c.property_id != property_id:
            raise invalid("The common area does not belong to this property.")
    if resident_id is not None:
        r = await db.get(Resident, resident_id)
        if not r or r.property_id != property_id:
            raise invalid("The resident is not registered at this property.")
    if lease_id is not None:
        lease = await db.get(Lease, lease_id)
        if not lease or (resident_id and lease.resident_id != resident_id) or (unit_id and lease.unit_id != unit_id):
            raise invalid("The lease does not match the resident and unit.")
        lease_unit = await db.get(Unit, lease.unit_id)
        if lease_unit.property_id != property_id:
            raise invalid("The lease belongs to another property.")
        out["unit_id"] = out["unit_id"] or lease.unit_id
        out["resident_id"] = out["resident_id"] or lease.resident_id
    elif resident_id is not None:
        q = select(Lease).where(Lease.resident_id == resident_id, Lease.status == "active")
        if unit_id:
            q = q.where(Lease.unit_id == unit_id)
        lease = (await db.scalars(q.order_by(Lease.start_date.desc()).limit(1))).first()
        if lease:
            out["lease_id"] = lease.id
            out["unit_id"] = out["unit_id"] or lease.unit_id
    return out


def _local_range(tz: str, date_from: date | None, date_to: date | None) -> tuple[datetime | None, datetime | None]:
    z = ZoneInfo(tz)
    start = datetime.combine(date_from, time.min, z) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, z) if date_to else None
    return start, end


def sla_filter(kind: str, at_risk_pct: int):
    now = datetime.now(timezone.utc)
    active = Ticket.status.in_(ACTIVE_STATUSES)
    if kind == "breached":
        return and_(active, or_(Ticket.resolve_breached.is_(True), Ticket.respond_breached.is_(True), Ticket.resolve_due_at < now))
    if kind == "at_risk":
        return and_(active, Ticket.status != "on_hold", Ticket.resolve_breached.is_(False), Ticket.resolve_due_at >= now,
                    func.now() >= Ticket.created_at + (Ticket.resolve_due_at - Ticket.created_at) * (at_risk_pct / 100.0))
    if kind == "attention":  # approaching or past target
        return or_(sla_filter("breached", at_risk_pct), sla_filter("at_risk", at_risk_pct))
    raise invalid("Unknown service level filter.")


async def _names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    ids.discard(None)  # type: ignore[arg-type]
    if not ids:
        return {}
    return dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all())


def _row(t: Ticket, cat, sub, prop, unit, area, res, assignee, at_risk_pct: int) -> dict:
    return {
        "number": t.number, "subject": t.subject, "status": t.status, "status_label": STATUS_LABEL[t.status],
        "priority": t.priority, "sentiment": t.sentiment, "category": cat, "subcategory": sub,
        "property": {"id": prop.id, "name": prop.name, "code": prop.code}, "unit": unit, "common_area": area,
        "resident": res, "caller_name": t.caller_name, "assignee": assignee, "created_at": t.created_at,
        "resolve_due_at": t.resolve_due_at, "sla": sla.status_of(t, at_risk_pct), "escalation_level": t.escalation_level,
        "needs_category_review": t.needs_category_review, "analysis_status": t.analysis_status, "channel": t.channel,
    }


async def _at_risk_pct(db: AsyncSession) -> int:
    s = await db.get(OrgSettings, 1)
    return s.at_risk_percent if s else 75


# ---------------------------------------------------------------------------
# Search and list
# ---------------------------------------------------------------------------
@router.get("/tickets")
async def list_tickets(
    ctx: Ctx = Depends(get_ctx), q: str = Query("", max_length=100), status: str = "", property_id: str = "",
    category_id: str = "", priority: str = "", sentiment: str = "", assignee: str = "", department_id: int | None = None,
    sla_state: str = Query("", alias="sla"), escalated: bool = False, needs_review: bool = False, date_from: date | None = None,
    date_to: date | None = None, sort: str = "newest", page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
):
    a = ctx.actor
    pct = await _at_risk_pct(ctx.db)
    conds = [ticket_visibility(a)]
    if q.strip():
        like = f"%{q.strip()}%"
        conds.append(or_(Ticket.number.ilike(like), Ticket.subject.ilike(like), Ticket.caller_name.ilike(like),
                         Unit.code.ilike(like), Resident.full_name.ilike(like), Resident.phone.ilike(like)))
    if status:
        wanted = set(ACTIVE_STATUSES) if status == "active" else set(status.split(","))
        if wanted - set(STATUS_LABEL):
            raise invalid("Unknown status.")
        conds.append(Ticket.status.in_(wanted))
    # Property, category, priority and sentiment filters take one value or several (comma separated).
    if pids := id_list(property_id, "property"):
        for pid in pids:
            a.require_property(pid)
        conds.append(Ticket.property_id.in_(pids))
    if cids := id_list(category_id, "category"):
        conds.append(or_(Ticket.category_id.in_(cids), Ticket.subcategory_id.in_(cids)))
    if prios := word_list(priority, PRIORITIES, "priority"):
        conds.append(Ticket.priority.in_(prios))
    if sents := word_list(sentiment, ("Positive", "Neutral", "Negative"), "sentiment"):
        conds.append(Ticket.sentiment.in_(sents))
    if assignee == "me":
        conds.append(Ticket.assignee_id == a.user_id)
    elif assignee == "unassigned":
        conds.append(Ticket.assignee_id.is_(None))
    elif assignee.isdigit():
        conds.append(Ticket.assignee_id == int(assignee))
    if department_id:
        conds.append(Ticket.department_id == department_id)
    if sla_state:
        conds.append(sla_filter(sla_state, pct))
    if escalated:
        conds.append(and_(Ticket.escalation_level > 0, Ticket.status.in_(ACTIVE_STATUSES)))
    if needs_review:
        conds.append(and_(Ticket.needs_category_review.is_(True), Ticket.status.in_(ACTIVE_STATUSES)))
    start, end = _local_range(ctx.actor.customer.timezone, date_from, date_to)
    if start:
        conds.append(Ticket.created_at >= start)
    if end:
        conds.append(Ticket.created_at < end)

    base = (select(Ticket, Cat.name, Sub.name, Property, Unit.code, CommonArea.name, Resident.full_name, Assignee.id, Assignee.full_name)
            .join(Property, Property.id == Ticket.property_id)
            .outerjoin(Cat, Cat.id == Ticket.category_id).outerjoin(Sub, Sub.id == Ticket.subcategory_id)
            .outerjoin(Unit, Unit.id == Ticket.unit_id).outerjoin(CommonArea, CommonArea.id == Ticket.common_area_id)
            .outerjoin(Resident, Resident.id == Ticket.resident_id).outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
            .where(*conds))
    total = await ctx.db.scalar(select(func.count()).select_from(base.with_only_columns(Ticket.id).subquery()))
    prio_rank = func.array_position(list(PRIORITIES), Ticket.priority)
    order = {"newest": [Ticket.created_at.desc()], "oldest": [Ticket.created_at.asc()],
             "priority": [prio_rank.asc(), Ticket.created_at.desc()],
             "due": [Ticket.resolve_due_at.asc().nulls_last()], "updated": [Ticket.updated_at.desc()]}.get(sort)
    if order is None:
        raise invalid("Unknown sort order.")
    rows = (await ctx.db.execute(base.order_by(*order, Ticket.id.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return {"total": total or 0, "page": page, "page_size": page_size, "items": [
        _row(t, cat, sub, prop, unit, area, res, {"id": aid, "name": aname} if aid else None, pct)
        for t, cat, sub, prop, unit, area, res, aid, aname in rows]}


@router.get("/tickets/counts")
async def queue_counts(ctx: Ctx = Depends(get_ctx)):
    """Badge counts for the navigation and queue tabs."""
    a = ctx.actor
    pct = await _at_risk_pct(ctx.db)
    vis = ticket_visibility(a)
    active = Ticket.status.in_(ACTIVE_STATUSES)

    async def n(*c):
        return await ctx.db.scalar(select(func.count()).select_from(Ticket).where(vis, *c)) or 0
    return {"active": await n(active), "mine": await n(active, Ticket.assignee_id == a.user_id),
            "unassigned": await n(active, Ticket.assignee_id.is_(None)), "attention": await n(sla_filter("attention", pct)),
            "breached": await n(sla_filter("breached", pct)), "escalated": await n(active, Ticket.escalation_level > 0),
            "needs_review": await n(active, Ticket.needs_category_review.is_(True))}


# ---------------------------------------------------------------------------
# Create (log a call)
# ---------------------------------------------------------------------------
@router.post("/tickets", status_code=201)
async def create_ticket(body: TicketCreate, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx),
                        idempotency_key: str | None = Header(default=None, max_length=80)):
    a = ctx.actor
    a.require("tickets.create")
    a.require_property(body.property_id)
    idem = f"idem:{a.customer.id}:{a.user_id}:{idempotency_key}" if idempotency_key else None
    if idem and (prev := await cache.get_json(idem)):
        return prev
    prop = await ctx.db.get(Property, body.property_id)
    if not prop or not prop.active:
        raise invalid("Choose an active property.")
    if body.channel not in CHANNELS:
        raise invalid("Choose how the resident contacted you.")
    if body.priority is not None and body.priority not in PRIORITIES:
        raise invalid("Choose a valid priority.")
    await _validate_category(ctx.db, body.category_id, body.subcategory_id)
    links = await _link_records(ctx.db, body.property_id, body.unit_id, body.common_area_id, body.resident_id, body.lease_id)
    caller = body.caller_name
    if links["resident_id"] and not caller:
        caller = (await ctx.db.get(Resident, links["resident_id"])).full_name
    if not caller:
        raise invalid("Enter the caller's name or choose the resident.")
    if not links["unit_id"] and not body.common_area_id:
        raise invalid("Choose the unit or the common area the issue is about.")

    t = Ticket(number=await next_number(ctx.db, prop.id, prop.code), property_id=prop.id, **links, caller_name=caller,
               caller_phone=body.caller_phone, channel=body.channel, subject=body.subject, description=body.description,
               category_id=body.category_id, subcategory_id=body.subcategory_id,
               category_source="staff" if body.category_id else "pending", priority=body.priority or "Normal",
               priority_source="staff" if body.priority else "auto", created_by_id=a.user_id, status="new",
               analysis_status="pending" if _ai_licensed(ctx) else "skipped")
    ctx.db.add(t)
    await ctx.db.flush()
    add_event(ctx.db, t, "created", "staff", f"Logged from a {body.channel.lower()} by {a.full_name}", actor_id=a.user_id)
    if not _ai_licensed(ctx):
        await sla.apply_targets(ctx.db, t)
        plan = await plan_allocation(ctx.db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id, priority=t.priority)
        await apply_plan(ctx.db, t, plan)
    await ctx.db.commit()
    if _ai_licensed(ctx):
        background.add_task(ai.enrich_ticket, a.customer.database_name, a.customer.id, t.id, True)
    await _changed(ctx)
    out = {"number": t.number, "id": t.id, "status": t.status}
    if idem:
        await cache.set_json(idem, out, 86400)
    return out


@router.post("/analysis/preview")
async def analysis_preview(body: PreviewIn, ctx: Ctx = Depends(get_ctx)):
    """Live suggestion while the call is being logged. Nothing is stored."""
    ctx.actor.require("tickets.create")
    if not _ai_licensed(ctx):
        return {"available": False}
    r = await ai.analyse_text(ctx.db, ctx.actor.customer.id, body.text)
    return {"available": True, **{k: r[k] for k in ("category_id", "category", "subcategory_id", "subcategory", "confidence", "alternatives",
                                                     "sentiment", "sentiment_confidence", "priority", "signals")}}


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------
def allowed_actions(ctx: Ctx, t: Ticket, reopen_days: int) -> list[str]:
    a, acts = ctx.actor, []
    work = _can_work(ctx, t)
    s = t.status
    if s in ("assigned", "reopened") and t.assignee_id == a.user_id and a.can("tickets.work"):
        acts.append("start")
    if s == "new" and t.assignee_id is None and a.can("tickets.work"):
        acts.append("take")
    if s in ("assigned", "in_progress", "reopened") and work:
        acts += ["hold", "resolve"]
    if s == "on_hold" and work:
        acts += ["resume", "resolve"]
    if s in ("assigned", "reopened") and a.can("tickets.work") and t.assignee_id == a.user_id:
        acts.append("decline")
    if s == "resolved" and (a.can("tickets.close") or work):
        acts.append("close")
    if s == "resolved" and (a.can("tickets.close") or a.can("tickets.edit")):
        acts.append("reopen")
    if s == "closed" and a.can("tickets.close") and t.closed_at and datetime.now(timezone.utc) - t.closed_at <= timedelta(days=reopen_days):
        acts.append("reopen")
    if s in ACTIVE_STATUSES and a.can("tickets.close"):
        acts += ["cancel", "duplicate"]
    if s in ACTIVE_STATUSES and a.can("tickets.assign"):
        acts += ["assign", "auto_assign"]
    if s not in ("cancelled", "duplicate") and a.can("tickets.reclassify"):
        acts.append("reclassify")
    if s not in ("cancelled", "duplicate", "closed") and (a.can("tickets.edit") or t.created_by_id == a.user_id):
        acts.append("edit")
    if s not in ("cancelled", "duplicate", "closed") and work:
        acts.append("reply")
    acts.append("note")
    if t.escalation_state == "waiting" and a.can("alerts.escalations") and s in ACTIVE_STATUSES:
        acts.append("acknowledge")
    return acts


@router.get("/tickets/{number}")
async def ticket_detail(number: str, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number)
    db = ctx.db
    settings = await db.get(OrgSettings, 1)
    prop = await db.get(Property, t.property_id)
    unit = await db.get(Unit, t.unit_id) if t.unit_id else None
    area = await db.get(CommonArea, t.common_area_id) if t.common_area_id else None
    res = await db.get(Resident, t.resident_id) if t.resident_id else None
    lease = await db.get(Lease, t.lease_id) if t.lease_id else None
    cat = await db.get(Category, t.category_id) if t.category_id else None
    sub = await db.get(Category, t.subcategory_id) if t.subcategory_id else None
    comments = (await db.scalars(select(TicketComment).where(TicketComment.ticket_id == t.id).order_by(TicketComment.created_at))).all()
    events = (await db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == t.id).order_by(TicketEvent.created_at.desc(), TicketEvent.id.desc()))).all()
    assigns = (await db.scalars(select(TicketAssignment).where(TicketAssignment.ticket_id == t.id).order_by(TicketAssignment.assigned_at.desc()))).all()
    preds = (await db.scalars(select(AiPrediction).where(AiPrediction.ticket_id == t.id).order_by(AiPrediction.id.desc()))).all()
    names = await _names(db, {t.assignee_id, t.backup_assignee_id, t.created_by_id, *(c.author_id for c in comments),
                              *(e.actor_id for e in events), *(x.user_id for x in assigns), *(x.backup_user_id for x in assigns),
                              *(x.assigned_by_id for x in assigns)})
    resident_history = []
    if res:
        resident_history = [{"number": n, "subject": s, "status": STATUS_LABEL[st], "sentiment": se, "created_at": c} for n, s, st, se, c in
                            (await db.execute(select(Ticket.number, Ticket.subject, Ticket.status, Ticket.sentiment, Ticket.created_at)
                                              .where(Ticket.resident_id == res.id, Ticket.id != t.id).order_by(Ticket.created_at.desc()).limit(5))).all()]
    cat_pred = next((p for p in preds if p.kind == "category"), None)
    return {
        "number": t.number, "subject": t.subject, "description": t.description, "status": t.status, "status_label": STATUS_LABEL[t.status],
        "priority": t.priority, "priority_source": t.priority_source, "severity": t.severity, "channel": t.channel,
        "caller_name": t.caller_name, "caller_phone": t.caller_phone,
        "property": {"id": prop.id, "name": prop.name, "code": prop.code},
        "unit": {"id": unit.id, "code": unit.code, "block": unit.block} if unit else None,
        "common_area": {"id": area.id, "name": area.name} if area else None,
        "resident": {"id": res.id, "name": res.full_name, "phone": res.phone, "email": res.email, "type": res.resident_type} if res else None,
        "lease": {"id": lease.id, "reference": lease.reference, "status": lease.status, "start_date": lease.start_date, "end_date": lease.end_date} if lease else None,
        "resident_history": resident_history,
        "category": {"id": cat.id, "name": cat.name} if cat else None, "subcategory": {"id": sub.id, "name": sub.name} if sub else None,
        "category_source": t.category_source, "category_confidence": t.category_confidence, "needs_category_review": t.needs_category_review,
        "category_alternatives": cat_pred.alternatives if cat_pred else [],
        "sentiment": t.sentiment, "sentiment_confidence": t.sentiment_confidence, "sentiment_score": t.sentiment_score,
        "urgency_signals": t.urgency_signals or [], "analysis_status": t.analysis_status,
        "assignee": {"id": t.assignee_id, "name": names.get(t.assignee_id)} if t.assignee_id else None,
        "backup": {"id": t.backup_assignee_id, "name": names.get(t.backup_assignee_id)} if t.backup_assignee_id else None,
        "created_by": names.get(t.created_by_id), "department_id": t.department_id,
        "created_at": t.created_at, "updated_at": t.updated_at, "assigned_at": t.assigned_at, "first_response_at": t.first_response_at,
        "resolved_at": t.resolved_at, "closed_at": t.closed_at, "cancelled_at": t.cancelled_at, "reopened_at": t.reopened_at,
        "respond_due_at": t.respond_due_at, "resolve_due_at": t.resolve_due_at, "respond_breached": t.respond_breached,
        "resolve_breached": t.resolve_breached, "hold_minutes": t.hold_minutes, "hold_reason": t.hold_reason,
        "sla": sla.status_of(t, settings.at_risk_percent if settings else 75),
        "escalation_level": t.escalation_level, "escalation_state": t.escalation_state, "escalation_reason": t.escalation_reason,
        "escalated_at": t.escalated_at, "resolution_notes": t.resolution_notes, "rating": t.rating, "is_imported": t.is_imported,
        "legacy": t.legacy,
        "comments": [{"id": c.id, "kind": c.kind, "body": c.body, "author": names.get(c.author_id, "Former staff member") if c.author_id else "PropDesk",
                      "sentiment": c.sentiment, "sentiment_confidence": c.sentiment_confidence, "created_at": c.created_at} for c in comments],
        "events": [{"id": e.id, "type": e.type, "source": e.source, "summary": e.summary, "actor": names.get(e.actor_id) if e.actor_id else None,
                    "created_at": e.created_at} for e in events],
        "assignments": [{"assignee": names.get(x.user_id), "backup": names.get(x.backup_user_id), "reason": x.reason, "explanation": x.explanation,
                         "assigned_by": names.get(x.assigned_by_id), "assigned_at": x.assigned_at, "released_at": x.released_at} for x in assigns],
        "allowed_actions": allowed_actions(ctx, t, settings.reopen_window_days if settings else 7),
    }


@router.patch("/tickets/{number}")
async def update_ticket(number: str, body: TicketUpdate, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    if "edit" not in allowed_actions(ctx, t, 7):
        raise forbidden("You cannot edit this ticket.")
    changes = {}
    data = body.model_dump(exclude_unset=True, exclude={"clear_links"})
    if "channel" in data and data["channel"] not in CHANNELS:
        raise invalid("Choose how the resident contacted you.")
    link_keys = ("unit_id", "common_area_id", "resident_id", "lease_id")
    if any(k in data for k in link_keys) or body.clear_links:
        merged = {k: (None if k in body.clear_links else data.get(k, getattr(t, k))) for k in link_keys}
        links = await _link_records(ctx.db, t.property_id, *(merged[k] for k in link_keys))
        for k, v in links.items():
            if getattr(t, k) != v:
                changes[k] = [getattr(t, k), v]
                setattr(t, k, v)
    for k in ("subject", "description", "caller_name", "caller_phone", "channel"):
        if k in data and data[k] is not None and getattr(t, k) != data[k].strip():
            changes[k] = [getattr(t, k)[:80], data[k].strip()[:80]]
            setattr(t, k, data[k].strip())
    if not changes:
        return {"number": t.number, "changed": []}
    add_event(ctx.db, t, "edited", "staff", f"Details updated: {', '.join(k.replace('_id', '').replace('_', ' ') for k in changes)}",
              actor_id=ctx.actor.user_id, detail={k: [str(v[0]), str(v[1])] for k, v in changes.items()})
    if "description" in changes and _ai_licensed(ctx):
        # Re-evaluate the call notes' sentiment as a new interaction.
        c = TicketComment(ticket_id=t.id, author_id=ctx.actor.user_id, kind="note", body=f"Call notes updated: {t.description}")
        ctx.db.add(c)
        await ctx.db.flush()
        background.add_task(ai.analyse_comment, ctx.actor.customer.database_name, ctx.actor.customer.id, c.id, True)
    await ctx.db.commit()
    await _changed(ctx)
    return {"number": t.number, "changed": list(changes)}


# ---------------------------------------------------------------------------
# Lifecycle actions
# ---------------------------------------------------------------------------
@router.post("/tickets/{number}/actions")
async def ticket_action(number: str, body: ActionIn, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    a, db = ctx.actor, ctx.db
    now = datetime.now(timezone.utc)
    settings = await db.get(OrgSettings, 1)
    allowed = allowed_actions(ctx, t, settings.reopen_window_days if settings else 7)
    if body.action not in allowed:
        raise conflict(f"This ticket is {STATUS_LABEL[t.status].lower()}; that action is not available to you now.", "INVALID_TRANSITION")
    note = body.note.strip()
    source = "manager" if a.can("tickets.assign") and t.assignee_id != a.user_id else "staff"

    def first_response():
        if not t.first_response_at:
            t.first_response_at = now
            if t.respond_due_at and now > t.respond_due_at:
                t.respond_breached, t.respond_breached_at = True, t.respond_breached_at or now

    def end_hold():
        if t.status == "on_hold" and t.hold_started_at:
            paused = int((now - t.hold_started_at).total_seconds() // 60)
            t.hold_minutes += paused
            if t.resolve_due_at:
                t.resolve_due_at += timedelta(minutes=paused)
            t.hold_started_at = None
            return paused
        return 0

    if body.action == "take":
        t.assignee_id, t.status, t.assigned_at = a.user_id, "in_progress", now
        db.add(TicketAssignment(ticket_id=t.id, user_id=a.user_id, reason="manual", explanation=f"{a.full_name} took the ticket from the queue",
                                assigned_by_id=a.user_id))
        first_response()
        add_event(db, t, "assigned", "staff", f"{a.full_name} took the ticket and started work", actor_id=a.user_id)
    elif body.action == "start":
        t.status = "in_progress"
        first_response()
        add_event(db, t, "started", source, f"Work started by {a.full_name}", actor_id=a.user_id)
    elif body.action == "hold":
        if len(note) < 3:
            raise invalid("Say why the ticket is on hold (for example, waiting for the resident or a spare part).")
        t.status_before_hold, t.status, t.hold_started_at, t.hold_reason = t.status, "on_hold", now, note[:200]
        first_response()
        add_event(db, t, "on_hold", source, f"On hold: {note[:200]}", actor_id=a.user_id)
    elif body.action == "resume":
        paused = end_hold()
        t.status = "in_progress" if t.status_before_hold in (None, "assigned", "in_progress") else t.status_before_hold
        t.hold_reason = ""
        add_event(db, t, "resumed", source, f"Work resumed after {paused} min on hold; resolution target moved accordingly", actor_id=a.user_id)
    elif body.action == "resolve":
        if len(note) < 5:
            raise invalid("Add resolution notes describing what was done.")
        end_hold()
        first_response()
        t.status, t.resolved_at, t.resolution_notes = "resolved", now, note
        if t.resolve_due_at and now > t.resolve_due_at and not t.resolve_breached:
            t.resolve_breached, t.resolve_breached_at = True, now
        if t.escalation_state == "waiting":
            t.escalation_state = "acknowledged"
        c = TicketComment(ticket_id=t.id, author_id=a.user_id, kind="resolution", body=note)
        db.add(c)
        await db.flush()
        background.add_task(ai.analyse_comment, a.customer.database_name, a.customer.id, c.id, _ai_licensed(ctx))
        add_event(db, t, "resolved", source, f"Resolved by {a.full_name}", actor_id=a.user_id)
        if t.created_by_id and t.created_by_id != a.user_id:
            await notify(db, [t.created_by_id], "resolved", f"{t.number} resolved", f"Please confirm with the resident and close it. {t.subject}",
                         ticket_id=t.id, dedupe=f"resolved:{t.id}:{int(now.timestamp())}")
    elif body.action == "close":
        t.status, t.closed_at = "closed", now
        if body.rating:
            t.rating = body.rating
        add_event(db, t, "closed", source, f"Closed by {a.full_name}" + (f" · resident rating {body.rating}/5" if body.rating else ""),
                  actor_id=a.user_id)
    elif body.action == "reopen":
        if len(note) < 5:
            raise invalid("Say why the ticket is being reopened.")
        t.status, t.reopened_at, t.resolved_at, t.closed_at = "reopened", now, None, None
        t.escalation_state = "none" if t.escalation_state == "acknowledged" else t.escalation_state
        await sla.apply_targets(db, t, base=now)
        c = TicketComment(ticket_id=t.id, author_id=a.user_id, kind="reply", body=note)
        db.add(c)
        await db.flush()
        background.add_task(ai.analyse_comment, a.customer.database_name, a.customer.id, c.id, _ai_licensed(ctx))
        add_event(db, t, "reopened", source, f"Reopened by {a.full_name}: {note[:200]}", actor_id=a.user_id)
        await notify(db, [t.assignee_id], "reopened", f"{t.number} reopened", note[:200], ticket_id=t.id, severity="warning",
                     dedupe=f"reopened:{t.id}:{int(now.timestamp())}")
    elif body.action == "cancel":
        if len(note) < 5:
            raise invalid("Say why the ticket is being cancelled.")
        end_hold()
        t.status, t.cancelled_at, t.resolution_notes = "cancelled", now, note
        add_event(db, t, "cancelled", source, f"Cancelled by {a.full_name}: {note[:200]}", actor_id=a.user_id)
    elif body.action == "duplicate":
        if not body.duplicate_of:
            raise invalid("Enter the original ticket number.")
        orig = await db.scalar(select(Ticket).where(Ticket.number == body.duplicate_of.strip().upper(), ticket_visibility(a)))
        if not orig or orig.id == t.id:
            raise invalid("The original ticket was not found.")
        end_hold()
        t.status, t.cancelled_at, t.duplicate_of_id = "duplicate", now, orig.id
        add_event(db, t, "duplicate", source, f"Marked as a duplicate of {orig.number} by {a.full_name}", actor_id=a.user_id)
        add_event(db, orig, "duplicate_linked", "system", f"{t.number} was merged into this ticket", actor_id=a.user_id)
    await db.commit()
    await _changed(ctx)
    return {"number": t.number, "status": t.status, "status_label": STATUS_LABEL[t.status]}


@router.post("/tickets/{number}/comments", status_code=201)
async def add_comment(number: str, body: CommentIn, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    a = ctx.actor
    if body.kind not in ("reply", "note"):
        raise invalid("Unknown update type.")
    allowed = allowed_actions(ctx, t, 7)
    if body.kind not in allowed:
        raise forbidden("You cannot add this kind of update to this ticket.")
    c = TicketComment(ticket_id=t.id, author_id=a.user_id, kind=body.kind, body=body.body.strip())
    ctx.db.add(c)
    if body.kind == "reply" and t.assignee_id == a.user_id and not t.first_response_at:
        now = datetime.now(timezone.utc)
        t.first_response_at = now
        if t.respond_due_at and now > t.respond_due_at:
            t.respond_breached, t.respond_breached_at = True, t.respond_breached_at or now
        if t.status in ("assigned", "reopened"):
            t.status = "in_progress"
    await ctx.db.flush()
    add_event(ctx.db, t, "reply" if body.kind == "reply" else "note", "staff",
              f"{'Update' if body.kind == 'reply' else 'Internal note'} added by {a.full_name}", actor_id=a.user_id)
    if t.assignee_id and t.assignee_id != a.user_id:
        await notify(ctx.db, [t.assignee_id], "comment", f"New update on {t.number}", body.body[:200], ticket_id=t.id,
                     dedupe=f"comment:{c.id}")
    await ctx.db.commit()
    background.add_task(ai.analyse_comment, a.customer.database_name, a.customer.id, c.id, _ai_licensed(ctx))
    await _changed(ctx)
    return {"id": c.id}


# ---------------------------------------------------------------------------
# Allocation actions
# ---------------------------------------------------------------------------
async def _eligible_assignee(ctx: Ctx, user_id: int, property_id: int) -> User:
    u = await ctx.db.get(User, user_id)
    if not u or not u.active or "tickets.work" not in u.role.permissions:
        raise invalid("Choose an active staff member who works on tickets.")
    if u.role.property_scope != "all" and not await ctx.db.scalar(
            select(UserProperty.user_id).where(UserProperty.user_id == user_id, UserProperty.property_id == property_id)):
        raise invalid(f"{u.full_name} does not cover this property.")
    return u


@router.post("/tickets/{number}/assign")
async def assign_ticket(number: str, body: AssignIn, ctx: Ctx = Depends(get_ctx)):
    from app.modules.allocation import Plan
    t = await _ticket(ctx, number, lock=True)
    a = ctx.actor
    if "assign" not in allowed_actions(ctx, t, 7):
        raise forbidden("You cannot reassign this ticket.")
    if body.assignee_id is not None and body.assignee_id == t.assignee_id:
        raise conflict("The ticket is already assigned to this person.")
    previous = t.assignee_id
    if body.assignee_id is None:
        plan = Plan(None, None, "manual", f"Returned to the unassigned queue by {a.full_name}", None, t.department_id)
    else:
        u = await _eligible_assignee(ctx, body.assignee_id, t.property_id)
        backup = body.backup_id
        if backup is not None:
            await _eligible_assignee(ctx, backup, t.property_id)
        else:
            auto = await plan_allocation(ctx.db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                         priority=t.priority, exclude=[u.id, *(t.declined_user_ids or [])])
            backup = auto.assignee_id
        why = f"Assigned to {u.full_name} by {a.full_name}" + (f": {body.note.strip()}" if body.note.strip() else "")
        plan = Plan(u.id, backup, "manual", why, None, u.department_id or t.department_id)
    if body.assignee_id is None:
        t.assignee_id = None
        t.status = "new" if t.status in ("assigned", "in_progress", "reopened") else t.status
        ctx.db.add(TicketAssignment(ticket_id=t.id, user_id=None, reason="manual", explanation=plan.explanation, assigned_by_id=a.user_id))
        add_event(ctx.db, t, "unassigned", "manager", plan.explanation, actor_id=a.user_id)
    else:
        await apply_plan(ctx.db, t, plan, actor_id=a.user_id, reason_override="manual")
    if previous and previous != t.assignee_id:
        await notify(ctx.db, [previous], "reassigned", f"{t.number} was reassigned", plan.explanation, ticket_id=t.id,
                     dedupe=f"reassigned_from:{t.id}:{previous}:{int(datetime.now(timezone.utc).timestamp())}")
    await audit(ctx.db, a, "ticket.assign", "ticket", t.number, plan.explanation, {"assignee_id": previous}, {"assignee_id": t.assignee_id})
    await ctx.db.commit()
    await _changed(ctx)
    return {"number": t.number, "assignee_id": t.assignee_id, "status": t.status}


@router.post("/tickets/{number}/auto-assign")
async def auto_assign(number: str, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    if "auto_assign" not in allowed_actions(ctx, t, 7):
        raise forbidden("You cannot reassign this ticket.")
    previous = t.assignee_id
    plan = await plan_allocation(ctx.db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                 priority=t.priority, exclude=t.declined_user_ids)
    await apply_plan(ctx.db, t, plan, actor_id=ctx.actor.user_id)
    await audit(ctx.db, ctx.actor, "ticket.auto_assign", "ticket", t.number, plan.explanation, {"assignee_id": previous}, {"assignee_id": t.assignee_id})
    await ctx.db.commit()
    await _changed(ctx)
    return {"number": t.number, "assignee_id": t.assignee_id, "explanation": plan.explanation}


@router.post("/tickets/{number}/decline")
async def decline_ticket(number: str, body: DeclineIn, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    a = ctx.actor
    if "decline" not in allowed_actions(ctx, t, 7):
        raise forbidden("Only the assigned staff member can decline a ticket before starting it.")
    label = ""
    if body.reason_id:
        r = await ctx.db.get(DeclineReason, body.reason_id)
        if not r or not r.active:
            raise invalid("Choose a reason.")
        label = r.label
    explanation = body.explanation.strip()
    if not label and len(explanation) < 5:
        raise invalid("Choose a reason or explain why you cannot take this ticket.")
    t.declined_user_ids = [*(t.declined_user_ids or []), a.user_id]
    add_event(ctx.db, t, "declined", "staff", f"{a.full_name} declined: {label or explanation}" + (f" ({explanation})" if label and explanation else ""),
              actor_id=a.user_id)
    plan = await plan_allocation(ctx.db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                 priority=t.priority, exclude=t.declined_user_ids)
    t.status = "new"
    await apply_plan(ctx.db, t, plan, reason_override="declined")
    await notify(ctx.db, await managers_for(ctx.db, t.property_id), "declined", f"{a.full_name} declined {t.number}",
                 f"{label or explanation} · now {'with ' + (await ctx.db.get(User, t.assignee_id)).full_name if t.assignee_id else 'unassigned'}",
                 ticket_id=t.id, severity="warning", dedupe=f"declined:{t.id}:{a.user_id}")
    await ctx.db.commit()
    await _changed(ctx)
    return {"number": t.number, "assignee_id": t.assignee_id}


@router.patch("/tickets/{number}/classification")
async def reclassify(number: str, body: ClassifyIn, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    a, db = ctx.actor, ctx.db
    if "reclassify" not in allowed_actions(ctx, t, 7):
        raise forbidden("Your role cannot change a ticket's category or priority.")
    if body.priority not in PRIORITIES:
        raise invalid("Choose a valid priority.")
    await _validate_category(db, body.category_id, body.subcategory_id)
    before = {"category_id": t.category_id, "subcategory_id": t.subcategory_id, "priority": t.priority}
    cat_changed = (t.category_id, t.subcategory_id) != (body.category_id, body.subcategory_id)
    prio_changed = t.priority != body.priority
    if not cat_changed and not prio_changed:
        if t.needs_category_review:
            t.needs_category_review = False
            t.category_source = "corrected" if t.category_source == "auto" else t.category_source
            add_event(db, t, "classified", "staff", f"Category confirmed by {a.full_name}", actor_id=a.user_id)
            await db.commit()
        return {"number": t.number, "changed": False}
    names = {c.id: c.name for c in (await db.scalars(select(Category).where(Category.id.in_([x for x in (body.category_id, body.subcategory_id) if x])))).all()}
    if cat_changed:
        pred = await db.scalar(select(AiPrediction).where(AiPrediction.ticket_id == t.id, AiPrediction.kind == "category").order_by(AiPrediction.id.desc()).limit(1))
        if pred:
            pred.corrected_label = names.get(body.subcategory_id) or names.get(body.category_id)
            pred.corrected_label_id = body.subcategory_id or body.category_id
            pred.corrected_by_id, pred.corrected_at = a.user_id, datetime.now(timezone.utc)
        t.category_id, t.subcategory_id, t.category_source = body.category_id, body.subcategory_id, "corrected"
    t.needs_category_review = False
    if prio_changed:
        t.priority, t.priority_source = body.priority, "corrected"
    await sla.apply_targets(db, t, base=datetime.now(timezone.utc) if t.analysis_status == "done" and t.status != "new" else None)
    what = []
    if cat_changed:
        what.append(f"category to {names.get(body.category_id)}{' / ' + names[body.subcategory_id] if body.subcategory_id else ''}")
    if prio_changed:
        what.append(f"priority to {body.priority}")
    add_event(db, t, "classified", "staff", f"{a.full_name} changed {' and '.join(what)}" + (f": {body.note.strip()}" if body.note.strip() else ""),
              actor_id=a.user_id, detail={"before": before})
    if body.reallocate and t.status in ("new", "assigned", "reopened"):
        plan = await plan_allocation(db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                     priority=t.priority, exclude=t.declined_user_ids)
        await apply_plan(db, t, plan, actor_id=a.user_id)
    await audit(db, a, "ticket.reclassify", "ticket", t.number, "; ".join(what), before,
                {"category_id": t.category_id, "subcategory_id": t.subcategory_id, "priority": t.priority})
    await db.commit()
    await _changed(ctx)
    return {"number": t.number, "changed": True}


@router.post("/tickets/{number}/escalation/acknowledge")
async def acknowledge(number: str, ctx: Ctx = Depends(get_ctx)):
    t = await _ticket(ctx, number, lock=True)
    if "acknowledge" not in allowed_actions(ctx, t, 7):
        raise conflict("There is no open escalation for you to acknowledge.")
    t.escalation_state = "acknowledged"
    add_event(ctx.db, t, "escalation_ack", "manager", f"Escalation acknowledged by {ctx.actor.full_name}", actor_id=ctx.actor.user_id)
    await ctx.db.commit()
    await _changed(ctx)
    return {"number": t.number, "escalation_state": t.escalation_state}


@router.get("/decline-reasons")
async def decline_reasons(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.db.scalars(select(DeclineReason).where(DeclineReason.active.is_(True)).order_by(DeclineReason.id))).all()
    return [{"id": r.id, "label": r.label} for r in rows]
