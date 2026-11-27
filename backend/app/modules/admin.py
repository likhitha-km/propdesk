"""Organisation administration: staff, roles, departments, categories, settings, audit, smart assist."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, case, delete, func, or_, select, update

from app.core import cache
from app.core.deps import Ctx, audit, get_ctx
from app.core.errors import AppError, conflict, forbidden, invalid, not_found
from app.core.permissions import OWNER_REQUIRED, VALID
from app.core.security import hash_password, temporary_password
from app.db.registry import Account, AuthSession, Membership, registry_session
from app.models import (ACTIVE_STATUSES, PRIORITIES, AiPrediction, AuditLog, Category, ClassifierModel, Department, DeclineReason, OrgSettings,
                        Property, Role, Ticket, User, UserProperty, UserSkill)
from app.modules.ai import inference
from app.modules.ai import service as ai

router = APIRouter(tags=["administration"])
AVAILABILITY = ("available", "busy", "on_leave", "off_duty")


# ---------------------------------------------------------------------------
# Staff
# ---------------------------------------------------------------------------
class StaffIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    phone: str = Field(default="", max_length=40)
    title: str = Field(default="", max_length=80)
    role_id: int
    department_id: int | None = None
    property_ids: list[int] = Field(default_factory=list, max_length=200)
    skill_category_ids: list[int] = Field(default_factory=list, max_length=100)
    max_open_tickets: int | None = Field(default=None, ge=1, le=100)
    active: bool = True


class AvailabilityIn(BaseModel):
    availability: str
    until: datetime | None = None
    note: str = Field(default="", max_length=200)
    reassign_unstarted: bool = False


def _can_see_staff(ctx: Ctx) -> None:
    a = ctx.actor
    if not any(a.can(p) for p in ("staff.manage", "tickets.assign", "allocation.manage", "dashboard.view")):
        raise forbidden()


async def _staff_rows(ctx: Ctx, only_ids: list[int] | None = None) -> list[dict]:
    db, a = ctx.db, ctx.actor
    users = (await db.scalars(select(User).order_by(User.active.desc(), User.full_name))).all()
    props = (await db.execute(select(UserProperty.user_id, UserProperty.property_id))).all()
    by_user: dict[int, list[int]] = {}
    for uid, pid in props:
        by_user.setdefault(uid, []).append(pid)
    skills: dict[int, list[int]] = {}
    for uid, cid in (await db.execute(select(UserSkill.user_id, UserSkill.category_id))).all():
        skills.setdefault(uid, []).append(cid)
    since = datetime.now(timezone.utc) - timedelta(days=30)
    stats = {uid: (o, r, m) for uid, o, r, m in (await db.execute(
        select(Ticket.assignee_id,
               func.count().filter(Ticket.status.in_(ACTIVE_STATUSES)),
               func.count().filter(Ticket.resolved_at >= since),
               func.count().filter(and_(Ticket.resolved_at >= since, Ticket.resolve_breached.is_(False))))
        .where(Ticket.assignee_id.is_not(None)).group_by(Ticket.assignee_id))).all()}
    depts = dict((await db.execute(select(Department.id, Department.name))).all())
    out = []
    for u in users:
        pids = list(a.property_ids) if u.role.property_scope == "all" else by_user.get(u.id, [])
        if not a.scope_all and not (set(pids) & a.property_ids) and u.id != a.user_id:
            continue  # staff outside the manager's properties are hidden
        if only_ids is not None and u.id not in only_ids:
            continue
        o, r, m = stats.get(u.id, (0, 0, 0))
        out.append({"id": u.id, "name": u.full_name, "email": u.email, "phone": u.phone, "title": u.title, "active": u.active,
                    "role": {"id": u.role.id, "name": u.role.name, "receives_tickets": "tickets.work" in u.role.permissions},
                    "department": {"id": u.department_id, "name": depts.get(u.department_id)} if u.department_id else None,
                    "availability": u.availability, "availability_until": u.availability_until, "availability_note": u.availability_note,
                    "property_ids": sorted(by_user.get(u.id, [])), "all_properties": u.role.property_scope == "all",
                    "skill_category_ids": sorted(skills.get(u.id, [])), "max_open_tickets": u.max_open_tickets,
                    "open_tickets": o, "resolved_30d": r, "resolved_on_time_30d": m, "last_assigned_at": u.last_assigned_at})
    return out


@router.get("/staff")
async def list_staff(ctx: Ctx = Depends(get_ctx)):
    _can_see_staff(ctx)
    return await _staff_rows(ctx)


async def _check_staff_input(ctx: Ctx, body: StaffIn) -> Role:
    a, db = ctx.actor, ctx.db
    role = await db.get(Role, body.role_id)
    if not role:
        raise invalid("Choose a role.")
    if (role.is_protected or role.property_scope == "all") and not a.can("roles.manage"):
        raise forbidden("Only an administrator can give someone access to every property.")
    if not role.is_protected and not set(role.permissions) <= set(a.permissions) and not a.can("roles.manage"):
        raise forbidden("You cannot give someone more access than you have.")
    if body.department_id and not await db.get(Department, body.department_id):
        raise invalid("Choose a department.")
    for pid in body.property_ids:
        a.require_property(pid)
    if body.skill_category_ids:
        found = (await db.scalars(select(Category.id).where(Category.id.in_(body.skill_category_ids)))).all()
        if len(set(found)) != len(set(body.skill_category_ids)):
            raise invalid("Unknown category in skills.")
    if role.property_scope == "assigned" and not body.property_ids:
        raise invalid("Choose at least one property for this person.")
    return role


async def _set_links(ctx: Ctx, user: User, body: StaffIn) -> None:
    db, a = ctx.db, ctx.actor
    # Only replace property links the actor controls; keep links to properties they cannot see.
    keep = [] if a.scope_all else (await db.scalars(select(UserProperty.property_id).where(
        UserProperty.user_id == user.id, UserProperty.property_id.not_in(a.property_ids or {-1})))).all()
    await db.execute(delete(UserProperty).where(UserProperty.user_id == user.id))
    db.add_all([UserProperty(user_id=user.id, property_id=p) for p in set(body.property_ids) | set(keep)])
    await db.execute(delete(UserSkill).where(UserSkill.user_id == user.id))
    db.add_all([UserSkill(user_id=user.id, category_id=c) for c in set(body.skill_category_ids)])


@router.post("/staff", status_code=201)
async def create_staff(body: StaffIn, ctx: Ctx = Depends(get_ctx)):
    a, db = ctx.actor, ctx.db
    a.require("staff.manage")
    await _check_staff_input(ctx, body)
    email = body.email.lower()
    lic = a.customer.licence
    active_users = await db.scalar(select(func.count()).select_from(User).where(User.active.is_(True)))
    if active_users >= lic.get("max_users", 0):
        raise AppError(403, "LICENCE_LIMIT", f"Your licence covers {lic.get('max_users')} active staff. Deactivate someone or contact PropDesk support.")
    if await db.scalar(select(User.id).where(User.email == email)):
        raise conflict("A staff member with this email already exists.")
    temp = None
    async with registry_session() as reg:
        acc = await reg.scalar(select(Account).where(Account.email == email))
        if not acc:
            temp = temporary_password()
            acc = Account(email=email, password_hash=hash_password(temp), full_name=body.full_name, must_change_password=True)
            reg.add(acc)
            await reg.flush()
        if not await reg.get(Membership, (acc.id, a.customer.id)):
            reg.add(Membership(account_id=acc.id, customer_id=a.customer.id))
        await reg.commit()
    u = User(account_id=acc.id, email=email, full_name=body.full_name, phone=body.phone, title=body.title, role_id=body.role_id,
             department_id=body.department_id, max_open_tickets=body.max_open_tickets, active=body.active)
    db.add(u)
    await db.flush()
    await _set_links(ctx, u, body)
    await audit(db, a, "staff.create", "user", u.id, f"Staff added: {u.full_name}", None, body.model_dump(mode="json"))
    await db.commit()
    return {"id": u.id, "temporary_password": temp,
            "message": "Share the temporary password securely; they must change it at first sign-in." if temp else
                       "This person already has a PropDesk sign-in and can now access your organisation."}


@router.put("/staff/{user_id}")
async def update_staff(user_id: int, body: StaffIn, ctx: Ctx = Depends(get_ctx)):
    a, db = ctx.actor, ctx.db
    a.require("staff.manage")
    u = await db.get(User, user_id)
    if not u or not await _staff_rows(ctx, [user_id]):
        raise not_found("Staff member")
    await _check_staff_input(ctx, body)
    if u.id == a.user_id and (body.role_id != u.role_id or not body.active):
        raise invalid("You cannot change your own role or deactivate yourself.")
    if body.email.lower() != u.email:
        raise invalid("The sign-in email cannot be changed here. Add the person again with the new email.")
    old_role = await db.get(Role, u.role_id)
    if old_role.is_protected and (body.role_id != u.role_id or not body.active):
        others = await db.scalar(select(func.count()).select_from(User).where(User.role_id == old_role.id, User.active.is_(True), User.id != u.id))
        if not others:
            raise invalid(f"At least one active {old_role.name} is required.")
    before = (await _staff_rows(ctx, [user_id]))[0]
    for k in ("full_name", "phone", "title", "role_id", "department_id", "max_open_tickets", "active"):
        setattr(u, k, getattr(body, k))
    await _set_links(ctx, u, body)
    if not body.active and u.account_id:
        async with registry_session() as reg:
            await reg.execute(delete(Membership).where(Membership.account_id == u.account_id, Membership.customer_id == a.customer.id))
            sessions = (await reg.scalars(select(AuthSession.token_hash).where(AuthSession.account_id == u.account_id,
                                                                                AuthSession.customer_id == a.customer.id))).all()
            await reg.execute(update(AuthSession).where(AuthSession.account_id == u.account_id, AuthSession.customer_id == a.customer.id)
                              .values(revoked_at=datetime.now(timezone.utc)))
            await reg.commit()
        await cache.delete(*[f"sess:{s}" for s in sessions])
    elif body.active and u.account_id:
        async with registry_session() as reg:
            if not await reg.get(Membership, (u.account_id, a.customer.id)):
                reg.add(Membership(account_id=u.account_id, customer_id=a.customer.id))
                await reg.commit()
    await audit(db, a, "staff.update", "user", u.id, f"Staff updated: {u.full_name}", before, body.model_dump(mode="json"))
    await db.commit()
    return {"id": u.id}


@router.post("/staff/{user_id}/reset-password")
async def reset_password(user_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("staff.manage")
    u = await ctx.db.get(User, user_id)
    if not u or not u.account_id or not await _staff_rows(ctx, [user_id]):
        raise not_found("Staff member")
    async with registry_session() as reg:
        acc = await reg.get(Account, u.account_id)
        if acc.is_platform_admin:
            raise forbidden("This sign-in is managed by the platform administrators.")
        others = (await reg.scalars(select(Membership.customer_id).where(Membership.account_id == acc.id))).all()
        if len(others) > 1:
            raise forbidden("This person also works for another organisation; ask them to change their password themselves.")
        temp = temporary_password()
        acc.password_hash, acc.must_change_password = hash_password(temp), True
        await reg.execute(update(AuthSession).where(AuthSession.account_id == acc.id).values(revoked_at=datetime.now(timezone.utc)))
        await reg.commit()
    await audit(ctx.db, ctx.actor, "staff.reset_password", "user", u.id, f"Password reset for {u.full_name}")
    await ctx.db.commit()
    return {"temporary_password": temp}


@router.patch("/staff/{user_id}/availability")
async def set_availability(user_id: int, body: AvailabilityIn, ctx: Ctx = Depends(get_ctx)):
    from app.modules.allocation import apply_plan, plan_allocation
    from app.modules.tickets.common import add_event
    a, db = ctx.actor, ctx.db
    if body.availability not in AVAILABILITY:
        raise invalid("Choose a valid availability.")
    if user_id != a.user_id:
        a.require("staff.manage", "You can only change your own availability.")
        if not await _staff_rows(ctx, [user_id]):
            raise not_found("Staff member")
    u = await db.get(User, user_id)
    if not u:
        raise not_found("Staff member")
    if body.until and body.until <= datetime.now(timezone.utc):
        raise invalid("The end time must be in the future.")
    before = u.availability
    u.availability, u.availability_until, u.availability_note = body.availability, body.until if body.availability != "available" else None, body.note
    moved = []
    if body.availability != "available" and body.reassign_unstarted:
        tickets = (await db.scalars(select(Ticket).where(Ticket.assignee_id == u.id, Ticket.status.in_(("assigned", "reopened")))
                                    .with_for_update())).all()
        for t in tickets:
            plan = await plan_allocation(db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                         priority=t.priority, exclude=[u.id, *(t.declined_user_ids or [])])
            if plan.assignee_id:
                plan.explanation = f"{u.full_name} is {body.availability.replace('_', ' ')}. " + plan.explanation
                add_event(db, t, "reallocated", "auto", plan.explanation)
                await apply_plan(db, t, plan, actor_id=a.user_id, reason_override="unavailable")
                moved.append(t.number)
    await audit(db, a, "staff.availability", "user", u.id, f"{u.full_name}: {before} -> {body.availability}", {"availability": before},
                body.model_dump(mode="json"))
    await db.commit()
    await cache.bump_version(a.customer.id)
    return {"id": u.id, "availability": u.availability, "reassigned": moved}


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------
class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=400)
    permissions: list[str] = Field(default_factory=list, max_length=50)
    property_scope: str = Field(default="assigned", pattern="^(all|assigned)$")


def _role_out(r: Role, users: int = 0) -> dict:
    return {"id": r.id, "name": r.name, "description": r.description, "permissions": sorted(r.permissions), "property_scope": r.property_scope,
            "is_protected": r.is_protected, "users": users}


@router.get("/roles")
async def list_roles(ctx: Ctx = Depends(get_ctx)):
    if not (ctx.actor.can("roles.manage") or ctx.actor.can("staff.manage")):
        raise forbidden()
    counts = dict((await ctx.db.execute(select(User.role_id, func.count()).where(User.active.is_(True)).group_by(User.role_id))).all())
    return [_role_out(r, counts.get(r.id, 0)) for r in (await ctx.db.scalars(select(Role).order_by(Role.is_protected.desc(), Role.name))).all()]


def _check_role(body: RoleIn, protected: bool) -> None:
    unknown = set(body.permissions) - VALID
    if unknown:
        raise invalid("Unknown permission.")
    if protected and (not OWNER_REQUIRED <= set(body.permissions) or body.property_scope != "all"):
        raise invalid("This role must keep staff, role and settings management and access to every property.")


@router.post("/roles", status_code=201)
async def create_role(body: RoleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("roles.manage")
    _check_role(body, False)
    if await ctx.db.scalar(select(Role.id).where(func.lower(Role.name) == body.name.strip().lower())):
        raise conflict("A role with this name already exists.")
    r = Role(name=body.name.strip(), description=body.description, permissions=sorted(set(body.permissions)), property_scope=body.property_scope)
    ctx.db.add(r)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "role.create", "role", r.id, f"Role created: {r.name}", None, _role_out(r))
    await ctx.db.commit()
    return _role_out(r)


@router.put("/roles/{role_id}")
async def update_role(role_id: int, body: RoleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("roles.manage")
    r = await ctx.db.get(Role, role_id)
    if not r:
        raise not_found("Role")
    _check_role(body, r.is_protected)
    if await ctx.db.scalar(select(Role.id).where(func.lower(Role.name) == body.name.strip().lower(), Role.id != r.id)):
        raise conflict("A role with this name already exists.")
    before = _role_out(r)
    r.name, r.description, r.permissions, r.property_scope = body.name.strip(), body.description, sorted(set(body.permissions)), body.property_scope
    await audit(ctx.db, ctx.actor, "role.update", "role", r.id, f"Role updated: {r.name}", before, _role_out(r))
    await ctx.db.commit()
    return _role_out(r)


@router.delete("/roles/{role_id}", status_code=204)
async def delete_role(role_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("roles.manage")
    r = await ctx.db.get(Role, role_id)
    if not r:
        raise not_found("Role")
    if r.is_protected:
        raise invalid("This role cannot be removed.")
    if await ctx.db.scalar(select(func.count()).select_from(User).where(User.role_id == r.id)):
        raise conflict("Move everyone to another role before removing this one.")
    await audit(ctx.db, ctx.actor, "role.delete", "role", r.id, f"Role removed: {r.name}", _role_out(r), None)
    await ctx.db.delete(r)
    await ctx.db.commit()


# ---------------------------------------------------------------------------
# Departments, categories, decline reasons
# ---------------------------------------------------------------------------
class DepartmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    active: bool = True


@router.get("/departments")
async def list_departments(ctx: Ctx = Depends(get_ctx)):
    return [{"id": d.id, "name": d.name, "description": d.description, "active": d.active}
            for d in (await ctx.db.scalars(select(Department).order_by(Department.name))).all()]


@router.post("/departments", status_code=201)
async def create_department(body: DepartmentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    if await ctx.db.scalar(select(Department.id).where(func.lower(Department.name) == body.name.strip().lower())):
        raise conflict("This department already exists.")
    d = Department(**{**body.model_dump(), "name": body.name.strip()})
    ctx.db.add(d)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "department.create", "department", d.id, f"Department added: {d.name}")
    await ctx.db.commit()
    return {"id": d.id}


@router.put("/departments/{dept_id}")
async def update_department(dept_id: int, body: DepartmentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    d = await ctx.db.get(Department, dept_id)
    if not d:
        raise not_found("Department")
    d.name, d.description, d.active = body.name.strip(), body.description, body.active
    await audit(ctx.db, ctx.actor, "department.update", "department", d.id, f"Department updated: {d.name}")
    await ctx.db.commit()
    return {"id": d.id}


class CategoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    parent_id: int | None = None
    description: str = Field(default="", max_length=300)
    department_id: int | None = None
    default_priority: str = "Normal"
    active: bool = True
    sort_order: int = 0


@router.get("/categories")
async def list_categories(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.db.scalars(select(Category).order_by(Category.sort_order, Category.name))).all()
    return [{"id": c.id, "name": c.name, "parent_id": c.parent_id, "description": c.description, "department_id": c.department_id,
             "default_priority": c.default_priority, "active": c.active, "sort_order": c.sort_order} for c in rows]


async def _check_category(ctx: Ctx, body: CategoryIn, self_id: int | None = None) -> None:
    if body.default_priority not in PRIORITIES:
        raise invalid("Choose a valid priority.")
    if body.parent_id is not None:
        parent = await ctx.db.get(Category, body.parent_id)
        if not parent or parent.parent_id is not None or parent.id == self_id:
            raise invalid("Sub-categories can only sit under a top-level category.")
        if self_id and await ctx.db.scalar(select(Category.id).where(Category.parent_id == self_id).limit(1)):
            raise invalid("A category with sub-categories cannot become a sub-category.")
    if body.department_id and not await ctx.db.get(Department, body.department_id):
        raise invalid("Choose a department.")
    q = select(Category.id).where(func.lower(Category.name) == body.name.strip().lower(),
                                  Category.parent_id.is_(None) if body.parent_id is None else Category.parent_id == body.parent_id)
    if self_id:
        q = q.where(Category.id != self_id)
    if await ctx.db.scalar(q):
        raise conflict("A category with this name already exists here.")


@router.post("/categories", status_code=201)
async def create_category(body: CategoryIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    await _check_category(ctx, body)
    c = Category(**{**body.model_dump(), "name": body.name.strip()})
    ctx.db.add(c)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "category.create", "category", c.id, f"Category added: {c.name}", None, body.model_dump())
    await ctx.db.commit()
    return {"id": c.id}


@router.put("/categories/{cat_id}")
async def update_category(cat_id: int, body: CategoryIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    c = await ctx.db.get(Category, cat_id)
    if not c:
        raise not_found("Category")
    await _check_category(ctx, body, cat_id)
    before = {k: getattr(c, k) for k in body.model_dump()}
    for k, v in body.model_dump().items():
        setattr(c, k, v.strip() if k == "name" else v)
    await audit(ctx.db, ctx.actor, "category.update", "category", c.id, f"Category updated: {c.name}", before, body.model_dump())
    await ctx.db.commit()
    return {"id": c.id}


class ReasonIn(BaseModel):
    label: str = Field(min_length=3, max_length=120)
    active: bool = True


@router.get("/settings/decline-reasons")
async def all_decline_reasons(ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    return [{"id": r.id, "label": r.label, "active": r.active} for r in (await ctx.db.scalars(select(DeclineReason).order_by(DeclineReason.id))).all()]


@router.post("/settings/decline-reasons", status_code=201)
async def add_decline_reason(body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    if await ctx.db.scalar(select(DeclineReason.id).where(func.lower(DeclineReason.label) == body.label.strip().lower())):
        raise conflict("This reason already exists.")
    r = DeclineReason(label=body.label.strip(), active=body.active)
    ctx.db.add(r)
    await ctx.db.commit()
    return {"id": r.id}


@router.put("/settings/decline-reasons/{reason_id}")
async def update_decline_reason(reason_id: int, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    r = await ctx.db.get(DeclineReason, reason_id)
    if not r:
        raise not_found("Reason")
    r.label, r.active = body.label.strip(), body.active
    await ctx.db.commit()
    return {"id": r.id}


# ---------------------------------------------------------------------------
# Organisation settings
# ---------------------------------------------------------------------------
class SettingsIn(BaseModel):
    org_name: str = Field(min_length=2, max_length=160)
    timezone: str = Field(max_length=64)
    at_risk_percent: int = Field(ge=10, le=99)
    escalate_l2_after_mins: int = Field(ge=10, le=60 * 24 * 7)
    negative_alert_confidence: float = Field(ge=0.5, le=0.99)
    category_min_confidence: float = Field(ge=0.1, le=0.95)
    auto_close_after_days: int = Field(ge=0, le=60)
    reopen_window_days: int = Field(ge=0, le=90)
    default_max_open_per_staff: int = Field(ge=1, le=100)


@router.get("/settings")
async def get_settings_(ctx: Ctx = Depends(get_ctx)):
    s = await ctx.db.get(OrgSettings, 1)
    return {k: getattr(s, k) for k in SettingsIn.model_fields}


@router.put("/settings")
async def put_settings(body: SettingsIn, ctx: Ctx = Depends(get_ctx)):
    from zoneinfo import available_timezones
    ctx.actor.require("settings.manage")
    if body.timezone not in available_timezones():
        raise invalid("Choose a valid time zone.")
    s = await ctx.db.get(OrgSettings, 1)
    before = {k: getattr(s, k) for k in SettingsIn.model_fields}
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    await audit(ctx.db, ctx.actor, "settings.update", "org_settings", 1, "Organisation settings updated", before, body.model_dump())
    await ctx.db.commit()
    return body.model_dump()


# ---------------------------------------------------------------------------
# Audit history
# ---------------------------------------------------------------------------
@router.get("/audit")
async def audit_history(page: int = Query(1, ge=1), entity: str = Query("", max_length=40), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("audit.view")
    q = select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.actor_id)
    if entity:
        q = q.where(AuditLog.entity == entity)
    total = await ctx.db.scalar(select(func.count()).select_from(q.with_only_columns(AuditLog.id).subquery()))
    rows = (await ctx.db.execute(q.order_by(AuditLog.created_at.desc()).offset((page - 1) * 50).limit(50))).all()
    return {"total": total or 0, "items": [{"id": x.id, "at": x.created_at, "actor": name or "System", "action": x.action, "entity": x.entity,
                                           "entity_id": x.entity_id, "summary": x.summary} for x, name in rows]}


# ---------------------------------------------------------------------------
# Smart assist (automatic categorisation quality)
# ---------------------------------------------------------------------------
@router.get("/smart-assist")
async def smart_assist(ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    db = ctx.db
    m = await db.scalar(select(ClassifierModel).where(ClassifierModel.is_active.is_(True)).order_by(ClassifierModel.id.desc()).limit(1))
    since = datetime.now(timezone.utc) - timedelta(days=90)
    # Live quality: automatic category suggestions that staff later reviewed.
    total, corrected, low = (await db.execute(select(
        func.count(), func.count().filter(AiPrediction.corrected_label_id.is_not(None)),
        func.count().filter(AiPrediction.confidence < 0.45))
        .where(AiPrediction.kind == "category", AiPrediction.applied.is_(True), AiPrediction.created_at >= since))).one()
    methods = dict((await db.execute(select(AiPrediction.method, func.count()).where(AiPrediction.created_at >= since)
                                     .group_by(AiPrediction.method))).all())
    labelled = await db.scalar(select(func.count()).select_from(Ticket).where(Ticket.category_source.in_(("import", "staff", "corrected"))))
    return {"history_model": {"trained_at": m.trained_at, "samples": m.samples, "classes": m.classes, "accuracy": m.accuracy,
                              "sub_accuracy": m.sub_accuracy, "notes": m.notes} if m else None,
            "labelled_tickets": labelled or 0, "status": inference.models_status(),
            "last_90_days": {"automatic_categories": total, "corrected_by_staff": corrected, "low_confidence": low,
                             "kept_without_change": (total - corrected) if total else 0, "methods": methods}}


@router.post("/smart-assist/retrain")
async def retrain(ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    m = await ai.train_org_model(ctx.db)
    if not m:
        raise invalid("At least 20 categorised tickets are needed to learn from your history.")
    await audit(ctx.db, ctx.actor, "smart_assist.retrain", "classifier", m.id, f"Learned from {m.samples} tickets")
    await ctx.db.commit()
    return {"samples": m.samples, "accuracy": m.accuracy, "sub_accuracy": m.sub_accuracy, "trained_at": m.trained_at}
