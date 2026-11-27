"""Allocation engine and its configuration API.

Order of decision for a ticket (property P, category C):
  1. The most specific active allocation rule: (P, sub-category) > (P, C) > (P, any) > (any, sub-category) > (any, C) > (any, any).
  2. Rule's primary staff member, then its backups in order - the first one who is
     available, covers P, has not declined the ticket and is under their workload cap.
  3. Team pool (if the rule allows it, or if no rule matches): available staff in the
     rule's / category's department with the category as a skill, least busy first.
  4. Nobody eligible -> ticket waits in the unassigned queue and managers are alerted.

The next eligible person after the assignee is recorded as the backup assignee.
Nobody is ever a permanent fixed assignee: availability and workload are checked
at the moment of allocation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx, audit, get_ctx
from app.core.errors import invalid, not_found
from app.models import (ACTIVE_STATUSES, AllocationRule, Category, OrgSettings, Property, Role, Ticket, TicketAssignment, User,
                        UserProperty, UserSkill)

router = APIRouter(tags=["allocation"])

AVAILABILITY_LABEL = {"available": "available", "busy": "busy", "on_leave": "on leave", "off_duty": "off duty"}


@dataclass
class Candidate:
    user_id: int
    name: str
    eligible: bool
    reasons: list[str]
    open_count: int
    source: str  # primary | backup | team


@dataclass
class Plan:
    assignee_id: int | None
    backup_id: int | None
    reason: str              # auto | backup | team_pool | none_available
    explanation: str
    rule_id: int | None
    department_id: int | None
    manager_ids: list[int] = field(default_factory=list)
    considered: list[Candidate] = field(default_factory=list)


async def open_counts(db: AsyncSession, user_ids: list[int]) -> dict[int, int]:
    if not user_ids:
        return {}
    rows = await db.execute(select(Ticket.assignee_id, func.count()).where(Ticket.assignee_id.in_(user_ids), Ticket.status.in_(ACTIVE_STATUSES))
                            .group_by(Ticket.assignee_id))
    return {u: n for u, n in rows.all()}


async def matching_rule(db: AsyncSession, property_id: int, category_id: int | None, subcategory_id: int | None) -> AllocationRule | None:
    cats = [c for c in (subcategory_id, category_id) if c]
    rules = (await db.scalars(select(AllocationRule).where(
        AllocationRule.active.is_(True),
        or_(AllocationRule.property_id == property_id, AllocationRule.property_id.is_(None)),
        or_(AllocationRule.category_id.in_(cats or [-1]), AllocationRule.category_id.is_(None))))).all()

    def specificity(r: AllocationRule) -> tuple:
        cat = 2 if r.category_id and r.category_id == subcategory_id else 1 if r.category_id else 0
        return (1 if r.property_id else 0, cat, -r.position, -r.id)
    return max(rules, key=specificity) if rules else None


async def plan_allocation(db: AsyncSession, *, property_id: int, category_id: int | None, subcategory_id: int | None,
                          priority: str, exclude: list[int] | None = None) -> Plan:
    exclude = set(exclude or [])
    settings = await db.get(OrgSettings, 1)
    default_cap = settings.default_max_open_per_staff if settings else 8
    rule = await matching_rule(db, property_id, category_id, subcategory_id)
    category = await db.get(Category, category_id) if category_id else None
    department_id = (rule.department_id if rule and rule.department_id else None) or (category.department_id if category else None)

    ordered: list[tuple[int, str]] = []
    if rule:
        if rule.primary_user_id:
            ordered.append((rule.primary_user_id, "primary"))
        ordered += [(u, "backup") for u in (rule.backup_user_ids or [])]
    if not rule or rule.use_team_pool:
        pool_q = (select(User.id).join(Role, Role.id == User.role_id)
                  .where(User.active.is_(True), Role.permissions.any("tickets.work")))
        skill_cats = [c for c in (category_id, subcategory_id) if c]
        has_skill = (select(UserSkill.user_id).where(UserSkill.category_id.in_(skill_cats or [-1]))).scalar_subquery()
        skilled = (await db.scalars(pool_q.where(User.id.in_(has_skill)))).all()
        if department_id:
            dept = (await db.scalars(pool_q.where(User.department_id == department_id))).all()
            team = [u for u in dept if u in skilled] or list(dept) or list(skilled)
        else:
            team = list(skilled)
        ordered += [(u, "team") for u in team if u not in {x for x, _ in ordered}]

    ids = [u for u, _ in ordered]
    users = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(ids or [-1])))).all()}
    covers = set((await db.scalars(select(UserProperty.user_id).where(UserProperty.property_id == property_id,
                                                                      UserProperty.user_id.in_(ids or [-1])))).all())
    counts = await open_counts(db, ids)

    considered: list[Candidate] = []
    for uid, source in ordered:
        u = users.get(uid)
        if not u:
            continue
        reasons = []
        if not u.active:
            reasons.append("inactive")
        if "tickets.work" not in u.role.permissions:
            reasons.append("role does not receive tickets")
        if u.role.property_scope != "all" and uid not in covers:
            reasons.append("does not cover this property")
        if u.availability != "available":
            reasons.append(AVAILABILITY_LABEL.get(u.availability, u.availability))
        if uid in exclude:
            reasons.append("declined this ticket")
        cap = u.max_open_tickets or default_cap
        if counts.get(uid, 0) >= cap:
            reasons.append(f"at workload limit ({cap} open)")
        considered.append(Candidate(uid, u.full_name, not reasons, reasons, counts.get(uid, 0), source))

    named = [c for c in considered if c.source != "team"]
    team = sorted([c for c in considered if c.source == "team"],
                  key=lambda c: (c.open_count, users[c.user_id].last_assigned_at or datetime.min.replace(tzinfo=timezone.utc), c.user_id))
    eligible = [c for c in named if c.eligible] + [c for c in team if c.eligible]
    considered = named + team

    managers = [rule.manager_user_id] if rule and rule.manager_user_id else []
    if not eligible:
        unavailable = "; ".join(f"{c.name} ({', '.join(c.reasons)})" for c in named[:3])
        return Plan(None, None, "none_available",
                    "No available staff member could take this ticket" + (f": {unavailable}" if unavailable else "") + ". It is waiting in the unassigned queue.",
                    rule.id if rule else None, department_id, managers, considered)
    first = eligible[0]
    backup = eligible[1].user_id if len(eligible) > 1 else None
    if first.source == "primary":
        reason, why = "auto", f"Assigned to {first.name}, the primary contact" + (f" ({rule.name})" if rule and rule.name else "") + "."
    elif first.source == "backup":
        skipped = [c for c in named if not c.eligible]
        lead = "; ".join(f"{c.name} is {', '.join(c.reasons)}" for c in skipped[:2])
        reason, why = "backup", f"{lead}. Assigned to backup {first.name}." if lead else f"Assigned to backup {first.name}."
    else:
        reason = "team_pool"
        skipped = "; ".join(f"{c.name} is {', '.join(c.reasons)}" for c in named if not c.eligible)
        why = (f"{skipped}. " if skipped else "") + f"Assigned to {first.name}, the least busy available team member ({first.open_count} open)."
    return Plan(first.user_id, backup, reason, why.strip(), rule.id if rule else None, department_id, managers, considered)


async def apply_plan(db: AsyncSession, t: Ticket, plan: Plan, *, actor_id: int | None = None, reason_override: str | None = None) -> None:
    """Writes the allocation to the ticket, its history and notifications."""
    from app.modules.notifications import managers_for, notify
    from app.modules.tickets.common import add_event

    now = datetime.now(timezone.utc)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"alloc:{t.id}"})
    open_rows = (await db.scalars(select(TicketAssignment).where(TicketAssignment.ticket_id == t.id, TicketAssignment.released_at.is_(None)))).all()
    for row in open_rows:
        row.released_at = now
    previous = t.assignee_id
    t.assignee_id, t.backup_assignee_id = plan.assignee_id, plan.backup_id
    t.department_id = plan.department_id or t.department_id
    reason = reason_override or plan.reason
    db.add(TicketAssignment(ticket_id=t.id, user_id=plan.assignee_id, backup_user_id=plan.backup_id, reason=reason,
                            explanation=plan.explanation[:300], rule_id=plan.rule_id, assigned_by_id=actor_id))
    if plan.assignee_id:
        if t.status in ("new", "assigned", "reopened") or (previous != plan.assignee_id and t.status == "in_progress"):
            t.status = "reopened" if t.status == "reopened" else "assigned"
        t.assigned_at = now
        u = await db.get(User, plan.assignee_id)
        if u:
            u.last_assigned_at = now
        add_event(db, t, "assigned", "manager" if actor_id else "auto", plan.explanation, actor_id=actor_id,
                  detail={"assignee_id": plan.assignee_id, "backup_id": plan.backup_id, "reason": reason})
        await notify(db, [plan.assignee_id], "assigned", f"New ticket assigned: {t.number}", f"{t.priority} · {t.subject}",
                     ticket_id=t.id, severity="warning" if t.priority in ("Urgent", "High") else "info",
                     dedupe=f"assigned:{t.id}:{plan.assignee_id}:{int(now.timestamp())}")
    else:
        if t.status in ("assigned", "in_progress"):
            t.status = "new"
        add_event(db, t, "unassigned", "auto", plan.explanation, actor_id=actor_id)
        recipients = set(plan.manager_ids) | set(await managers_for(db, t.property_id))
        await notify(db, recipients, "no_staff", f"{t.number} needs an owner", plan.explanation, ticket_id=t.id,
                     severity="critical" if t.priority in ("Urgent", "High") else "warning", dedupe=f"no_staff:{t.id}:{int(now.timestamp()) // 600}")


# --- API: rules and preview -------------------------------------------------------------
class RuleIn(BaseModel):
    name: str = Field(default="", max_length=120)
    property_id: int | None = None
    category_id: int | None = None
    department_id: int | None = None
    primary_user_id: int | None = None
    backup_user_ids: list[int] = Field(default_factory=list, max_length=10)
    use_team_pool: bool = True
    manager_user_id: int | None = None
    position: int = 0
    active: bool = True


def _rule_out(r: AllocationRule) -> dict:
    return {k: getattr(r, k) for k in ("id", "name", "property_id", "category_id", "department_id", "primary_user_id", "backup_user_ids",
                                       "use_team_pool", "manager_user_id", "position", "active")}


async def _validate_rule(ctx: Ctx, body: RuleIn) -> None:
    a = ctx.actor
    if body.property_id is not None:
        a.require_property(body.property_id)
        if not await ctx.db.get(Property, body.property_id):
            raise invalid("Unknown property.")
    elif not a.scope_all:
        raise invalid("Choose one of your properties for this rule.")
    if body.category_id is not None and not await ctx.db.get(Category, body.category_id):
        raise invalid("Unknown category.")
    people = [u for u in [body.primary_user_id, body.manager_user_id, *body.backup_user_ids] if u]
    if body.primary_user_id and body.primary_user_id in body.backup_user_ids:
        raise invalid("The primary contact cannot also be a backup.")
    if len(set(body.backup_user_ids)) != len(body.backup_user_ids):
        raise invalid("Each backup can only be listed once.")
    found = set((await ctx.db.scalars(select(User.id).where(User.id.in_(people or [-1]), User.active.is_(True)))).all())
    if set(people) - found:
        raise invalid("Choose active staff members.")
    if not body.primary_user_id and not body.backup_user_ids and not body.use_team_pool:
        raise invalid("A rule needs a primary contact, a backup or the team pool.")


def _can_manage_rule(ctx: Ctx, r: AllocationRule) -> bool:
    return ctx.actor.scope_all or (r.property_id is not None and ctx.actor.can_access_property(r.property_id))


@router.get("/allocation-rules")
async def list_rules(ctx: Ctx = Depends(get_ctx)):
    rules = (await ctx.db.scalars(select(AllocationRule).order_by(AllocationRule.property_id.nulls_last(), AllocationRule.position, AllocationRule.id))).all()
    return [_rule_out(r) for r in rules if r.property_id is None or ctx.actor.can_access_property(r.property_id)]


@router.post("/allocation-rules", status_code=201)
async def create_rule(body: RuleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("allocation.manage")
    await _validate_rule(ctx, body)
    r = AllocationRule(**body.model_dump())
    ctx.db.add(r)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "allocation_rule.create", "allocation_rule", r.id, f"Rule created: {r.name}", None, body.model_dump())
    await ctx.db.commit()
    return _rule_out(r)


@router.put("/allocation-rules/{rule_id}")
async def update_rule(rule_id: int, body: RuleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("allocation.manage")
    r = await ctx.db.get(AllocationRule, rule_id)
    if not r or not _can_manage_rule(ctx, r):
        raise not_found("Rule")
    await _validate_rule(ctx, body)
    before = _rule_out(r)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    await audit(ctx.db, ctx.actor, "allocation_rule.update", "allocation_rule", r.id, f"Rule updated: {r.name}", before, body.model_dump())
    await ctx.db.commit()
    return _rule_out(r)


@router.delete("/allocation-rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("allocation.manage")
    r = await ctx.db.get(AllocationRule, rule_id)
    if not r or not _can_manage_rule(ctx, r):
        raise not_found("Rule")
    await audit(ctx.db, ctx.actor, "allocation_rule.delete", "allocation_rule", r.id, f"Rule removed: {r.name}", _rule_out(r), None)
    await ctx.db.delete(r)
    await ctx.db.commit()


class PreviewIn(BaseModel):
    property_id: int
    category_id: int | None = None
    subcategory_id: int | None = None
    priority: str = "Normal"


@router.post("/allocation/preview")
async def preview(body: PreviewIn, ctx: Ctx = Depends(get_ctx)):
    """Who would get a ticket right now - used by the call logging form and the rules page."""
    ctx.actor.require_property(body.property_id)
    plan = await plan_allocation(ctx.db, property_id=body.property_id, category_id=body.category_id, subcategory_id=body.subcategory_id,
                                 priority=body.priority)
    return {"assignee_id": plan.assignee_id, "backup_id": plan.backup_id, "reason": plan.reason, "explanation": plan.explanation,
            "rule_id": plan.rule_id, "candidates": [c.__dict__ for c in plan.considered[:12]]}
