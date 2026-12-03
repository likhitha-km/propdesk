"""Service level targets, status and the periodic SLA / escalation monitor.

Targets: response and resolution minutes per priority, optionally overridden per
category (configured under Settings -> Service levels). Clocks run 24x7; time
spent On Hold is added to the resolution deadline. Breach flags and times are
persisted on the ticket so reports never recompute history.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx, audit, get_ctx
from app.core.errors import invalid
from app.models import ACTIVE_STATUSES, PRIORITIES, Category, OrgSettings, SlaPolicy, Ticket, TicketComment

router = APIRouter(prefix="/sla-policies", tags=["service levels"])

FALLBACK = {"Urgent": (30, 240), "High": (60, 480), "Normal": (240, 1440), "Low": (480, 4320)}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


async def policy_for(db: AsyncSession, category_id: int | None, subcategory_id: int | None, priority: str) -> tuple[int, int]:
    rows = (await db.execute(select(SlaPolicy).where(SlaPolicy.priority == priority,
                                                     (SlaPolicy.category_id.in_([c for c in (subcategory_id, category_id) if c])) |
                                                     SlaPolicy.category_id.is_(None)))).scalars().all()
    by_cat = {p.category_id: p for p in rows}
    for key in [c for c in (subcategory_id, category_id) if c] + [None]:
        if key in by_cat:
            p = by_cat[key]
            return p.respond_mins, p.resolve_mins
    return FALLBACK.get(priority, FALLBACK["Normal"])


async def apply_targets(db: AsyncSession, t: Ticket, *, base: datetime | None = None) -> None:
    """(Re)computes due times. `base` defaults to the ticket's creation time."""
    respond, resolve = await policy_for(db, t.category_id, t.subcategory_id, t.priority)
    start = base or t.created_at or now_utc()
    paused = (t.hold_minutes or 0) if base is None else 0  # hold time already spent counts only from creation
    if not t.first_response_at:
        t.respond_due_at = start + timedelta(minutes=respond)
    t.resolve_due_at = start + timedelta(minutes=resolve + paused)
    t.at_risk_alerted_at = None


def status_of(t: Ticket, at_risk_percent: int, now: datetime | None = None) -> dict:
    """Display state: within | at_risk | breached | paused | met | missed | none."""
    now = now or now_utc()
    if not t.resolve_due_at:
        return {"state": "none", "remaining_mins": None, "percent_elapsed": None, "respond": "none"}
    total = max(1.0, (t.resolve_due_at - t.created_at).total_seconds() / 60)
    respond = ("met" if t.first_response_at and t.respond_due_at and t.first_response_at <= t.respond_due_at
               else "missed" if t.respond_breached or (t.first_response_at and t.respond_due_at and t.first_response_at > t.respond_due_at)
               else "breached" if t.respond_due_at and now > t.respond_due_at
               else "pending")
    if t.status in ("resolved", "closed"):
        end = t.resolved_at or t.closed_at or now
        ok = end <= t.resolve_due_at and not t.resolve_breached
        return {"state": "met" if ok else "missed", "remaining_mins": round((t.resolve_due_at - end).total_seconds() / 60),
                "percent_elapsed": min(100, round(((end - t.created_at).total_seconds() / 60) / total * 100)), "respond": respond}
    if t.status in ("cancelled", "duplicate"):
        return {"state": "none", "remaining_mins": None, "percent_elapsed": None, "respond": respond}
    effective_now = now
    if t.status == "on_hold" and t.hold_started_at:
        effective_now = t.hold_started_at  # clock paused
    remaining = (t.resolve_due_at - effective_now).total_seconds() / 60
    elapsed_pct = round(max(0.0, total - remaining) / total * 100)
    if remaining < 0 or t.resolve_breached:
        state = "breached"
    elif t.status == "on_hold":
        state = "paused"
    elif elapsed_pct >= at_risk_percent:
        state = "at_risk"
    else:
        state = "within"
    return {"state": state, "remaining_mins": round(remaining), "percent_elapsed": min(100, elapsed_pct), "respond": respond}


# --- Periodic monitor -----------------------------------------------------------------
async def run_checks(db: AsyncSession, now: datetime | None = None) -> dict:
    """Marks breaches, sends approaching/breach alerts and escalates. Idempotent (dedupe keys + flags)."""
    from app.modules.notifications import managers_for, notify, users_with_permission
    from app.modules.tickets.common import add_event

    now = now or now_utc()
    settings = await db.get(OrgSettings, 1)
    at_risk_pct = settings.at_risk_percent if settings else 75
    l2_after = timedelta(minutes=settings.escalate_l2_after_mins if settings else 120)
    counts = {"respond_breached": 0, "resolve_breached": 0, "at_risk": 0, "escalated_l1": 0, "escalated_l2": 0}
    tickets = (await db.scalars(select(Ticket).where(Ticket.status.in_(ACTIVE_STATUSES)).with_for_update(skip_locked=True))).all()
    for t in tickets:
        paused = t.status == "on_hold"
        # Response target: met by the first staff response.
        if not t.first_response_at and not t.respond_breached and t.respond_due_at and now > t.respond_due_at:
            t.respond_breached, t.respond_breached_at = True, now
            counts["respond_breached"] += 1
            add_event(db, t, "sla_breach", "system", "Response target missed")
            await notify(db, [t.assignee_id], "sla_breached", f"{t.number}: response target missed",
                         t.subject, ticket_id=t.id, severity="warning", dedupe=f"respond_breach:{t.id}")
        if not paused and t.resolve_due_at:
            if not t.resolve_breached and now > t.resolve_due_at:
                t.resolve_breached, t.resolve_breached_at = True, now
                counts["resolve_breached"] += 1
                add_event(db, t, "sla_breach", "system", "Resolution target missed")
                await notify(db, [t.assignee_id], "sla_breached", f"{t.number}: resolution target missed", t.subject,
                             ticket_id=t.id, severity="critical", dedupe=f"resolve_breach:{t.id}")
            elif not t.resolve_breached and not t.at_risk_alerted_at:
                st = status_of(t, at_risk_pct, now)
                if st["state"] == "at_risk":
                    t.at_risk_alerted_at = now
                    counts["at_risk"] += 1
                    add_event(db, t, "sla_at_risk", "system", f"Approaching resolution target ({st['remaining_mins']} min left)")
                    recipients = [t.assignee_id] + (await managers_for(db, t.property_id) if t.priority in ("Urgent", "High") else [])
                    await notify(db, recipients, "sla_at_risk", f"{t.number}: approaching resolution target",
                                 f"{st['remaining_mins']} minutes left · {t.subject}", ticket_id=t.id, severity="warning",
                                 dedupe=f"at_risk:{t.id}")
        # Escalation: breach or sustained negative sentiment -> level 1 (property managers) -> level 2 (organisation-wide).
        reason = ""
        if t.escalation_level == 0:
            if t.resolve_breached or t.respond_breached:
                reason = "Service level target missed"
            elif t.sentiment == "Negative" and await sustained_negative(db, t):
                reason = "Resident remains unhappy across several interactions"
        if t.escalation_level == 0 and reason:
            t.escalation_level, t.escalation_state, t.escalated_at, t.escalation_reason = 1, "waiting", now, reason
            counts["escalated_l1"] += 1
            add_event(db, t, "escalated", "system", f"Escalated to property management: {reason}")
            await notify(db, set(await managers_for(db, t.property_id)) | {t.assignee_id}, "escalated", f"Escalation: {t.number}",
                         f"{reason} · {t.subject}", ticket_id=t.id, severity="critical", dedupe=f"escalate:{t.id}:1")
        elif (t.escalation_level == 1 and t.escalation_state == "waiting" and t.escalated_at and now - t.escalated_at >= l2_after
              and not t.escalation_reason.startswith("Already overdue when imported")):
            t.escalation_level, t.escalation_state, t.escalated_at = 2, "exhausted", now
            counts["escalated_l2"] += 1
            add_event(db, t, "escalated", "system", "Escalated to senior management (not acknowledged in time)")
            await notify(db, set(await users_with_permission(db, t.property_id, "alerts.escalations", org_wide_only=True)) | {t.assignee_id},
                         "escalated", f"Escalation (level 2): {t.number}", f"{t.escalation_reason} · {t.subject}",
                         ticket_id=t.id, severity="critical", dedupe=f"escalate:{t.id}:2")
    await db.commit()
    return counts


async def sustained_negative(db: AsyncSession, t: Ticket) -> bool:
    """Two most recent analysed interactions (call notes or replies) both negative."""
    recent = (await db.scalars(select(TicketComment.sentiment).where(TicketComment.ticket_id == t.id, TicketComment.sentiment.is_not(None),
                                                                     TicketComment.kind == "reply")
                               .order_by(TicketComment.created_at.desc()).limit(2))).all()
    labels = list(recent)
    if len(labels) == 1:
        labels.append(t.sentiment)  # the original call notes
    return len(labels) >= 2 and all(lab == "Negative" for lab in labels[:2]) and t.sentiment == "Negative"


# --- Configuration API ------------------------------------------------------------------
class PolicyIn(BaseModel):
    category_id: int | None = None
    priority: str
    respond_mins: int = Field(gt=0, le=60 * 24 * 60)
    resolve_mins: int = Field(gt=0, le=60 * 24 * 90)


class PoliciesIn(BaseModel):
    policies: list[PolicyIn] = Field(max_length=500)


@router.get("")
async def list_policies(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.db.scalars(select(SlaPolicy).order_by(SlaPolicy.category_id.nulls_first(), SlaPolicy.priority))).all()
    return [{"id": p.id, "category_id": p.category_id, "priority": p.priority, "respond_mins": p.respond_mins,
             "resolve_mins": p.resolve_mins} for p in rows]


@router.put("")
async def replace_policies(body: PoliciesIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    seen = set()
    cat_ids = set((await ctx.db.scalars(select(Category.id))).all())
    for p in body.policies:
        if p.priority not in PRIORITIES:
            raise invalid(f"Unknown priority {p.priority}.")
        if p.category_id is not None and p.category_id not in cat_ids:
            raise invalid("Unknown category.")
        if p.resolve_mins < p.respond_mins:
            raise invalid("Resolution time must be at least the response time.")
        key = (p.category_id, p.priority)
        if key in seen:
            raise invalid("Each category and priority can only have one target.")
        seen.add(key)
    if not all((None, pr) in seen for pr in PRIORITIES):
        raise invalid("Default targets are required for every priority.")
    before = await list_policies(ctx)
    await ctx.db.execute(delete(SlaPolicy))
    ctx.db.add_all([SlaPolicy(**p.model_dump()) for p in body.policies])
    await audit(ctx.db, ctx.actor, "sla.update", "sla_policies", "", "Service level targets updated", {"policies": before},
                {"policies": [p.model_dump() for p in body.policies]})
    await ctx.db.commit()
    return await list_policies(ctx)
