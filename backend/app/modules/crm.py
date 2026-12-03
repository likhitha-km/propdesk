"""Portfolio records: properties, units, common areas, residents and leases.

All reads and writes are limited to the properties the signed-in user can access.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, or_, select

from app.core.deps import Ctx, audit, get_ctx
from app.core.errors import AppError, conflict, id_list, invalid, not_found
from app.models import ACTIVE_STATUSES, CommonArea, Lease, Property, Resident, Ticket, Unit
from app.modules.tickets.common import STATUS_LABEL

router = APIRouter(tags=["records"])


def _scope(ctx: Ctx):
    return ctx.actor.property_ids or {-1}


# --- Properties ----------------------------------------------------------------------
class PropertyIn(BaseModel):
    code: str = Field(min_length=2, max_length=10, pattern=r"^[A-Za-z0-9]+$")
    name: str = Field(min_length=2, max_length=160)
    address: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=80)
    property_type: str = Field(default="Residential community", max_length=40)
    office_phone: str = Field(default="", max_length=40)
    active: bool = True


def _prop(p: Property, counts: dict | None = None) -> dict:
    out = {k: getattr(p, k) for k in ("id", "code", "name", "address", "city", "property_type", "office_phone", "active")}
    if counts is not None:
        out.update(counts)
    return out


@router.get("/properties")
async def list_properties(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.db.scalars(select(Property).where(Property.id.in_(_scope(ctx))).order_by(Property.name))).all()
    units = dict((await ctx.db.execute(select(Unit.property_id, func.count()).group_by(Unit.property_id))).all())
    open_ = dict((await ctx.db.execute(select(Ticket.property_id, func.count()).where(Ticket.status.in_(ACTIVE_STATUSES))
                                       .group_by(Ticket.property_id))).all())
    residents = dict((await ctx.db.execute(select(Resident.property_id, func.count()).group_by(Resident.property_id))).all())
    return [_prop(p, {"units": units.get(p.id, 0), "open_tickets": open_.get(p.id, 0), "residents": residents.get(p.id, 0)}) for p in rows]


@router.post("/properties", status_code=201)
async def create_property(body: PropertyIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    lic = ctx.actor.customer.licence
    count = await ctx.db.scalar(select(func.count()).select_from(Property).where(Property.active.is_(True)))
    if count >= lic.get("max_sites", 0):
        raise AppError(403, "LICENCE_LIMIT", f"Your licence covers {lic.get('max_sites')} properties. Contact PropDesk support to add more.")
    if await ctx.db.scalar(select(Property.id).where(func.upper(Property.code) == body.code.upper())):
        raise conflict("Another property already uses this code.")
    p = Property(**{**body.model_dump(), "code": body.code.upper()})
    ctx.db.add(p)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "property.create", "property", p.id, f"Property added: {p.name}", None, _prop(p))
    await ctx.db.commit()
    return _prop(p)


@router.put("/properties/{property_id}")
async def update_property(property_id: int, body: PropertyIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("settings.manage")
    ctx.actor.require_property(property_id)
    p = await ctx.db.get(Property, property_id)
    if not p:
        raise not_found("Property")
    if body.code.upper() != p.code and await ctx.db.scalar(select(func.count()).select_from(Ticket).where(Ticket.property_id == p.id)):
        raise conflict("The code is used in existing ticket numbers and cannot be changed.")
    before = _prop(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v.upper() if k == "code" else v)
    await audit(ctx.db, ctx.actor, "property.update", "property", p.id, f"Property updated: {p.name}", before, _prop(p))
    await ctx.db.commit()
    return _prop(p)


# --- Units and common areas ---------------------------------------------------------------
class UnitIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    block: str = Field(default="", max_length=40)
    floor: int | None = Field(default=None, ge=-5, le=200)
    unit_type: str = Field(default="", max_length=40)
    status: str = Field(default="occupied", pattern="^(occupied|vacant)$")


@router.get("/properties/{property_id}/units")
async def list_units(property_id: int, q: str = Query("", max_length=40), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.view")
    ctx.actor.require_property(property_id)
    query = select(Unit).where(Unit.property_id == property_id)
    if q:
        query = query.where(Unit.code.ilike(f"%{q}%"))
    units = (await ctx.db.scalars(query.order_by(Unit.block, Unit.floor, Unit.code).limit(500))).all()
    leases = (await ctx.db.execute(select(Lease.unit_id, Resident.id, Resident.full_name, Lease.reference)
                                   .join(Resident, Resident.id == Lease.resident_id)
                                   .where(Lease.unit_id.in_([u.id for u in units] or [-1]), Lease.status == "active"))).all()
    occ: dict[int, list] = {}
    for uid, rid, name, ref in leases:
        occ.setdefault(uid, []).append({"resident_id": rid, "name": name, "lease": ref})
    return [{"id": u.id, "code": u.code, "block": u.block, "floor": u.floor, "unit_type": u.unit_type, "status": u.status,
             "occupants": occ.get(u.id, [])} for u in units]


@router.post("/properties/{property_id}/units", status_code=201)
async def create_unit(property_id: int, body: UnitIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    ctx.actor.require_property(property_id)
    if await ctx.db.scalar(select(Unit.id).where(Unit.property_id == property_id, func.upper(Unit.code) == body.code.strip().upper())):
        raise conflict("This unit already exists.")
    u = Unit(property_id=property_id, **{**body.model_dump(), "code": body.code.strip().upper()})
    ctx.db.add(u)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "unit.create", "unit", u.id, f"Unit {u.code} added")
    await ctx.db.commit()
    return {"id": u.id, "code": u.code}


@router.get("/properties/{property_id}/common-areas")
async def list_common_areas(property_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require_property(property_id)
    rows = (await ctx.db.scalars(select(CommonArea).where(CommonArea.property_id == property_id).order_by(CommonArea.name))).all()
    return [{"id": c.id, "name": c.name} for c in rows]


class AreaIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


@router.post("/properties/{property_id}/common-areas", status_code=201)
async def create_common_area(property_id: int, body: AreaIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    ctx.actor.require_property(property_id)
    if await ctx.db.scalar(select(CommonArea.id).where(CommonArea.property_id == property_id, func.lower(CommonArea.name) == body.name.strip().lower())):
        raise conflict("This common area already exists.")
    c = CommonArea(property_id=property_id, name=body.name.strip())
    ctx.db.add(c)
    await ctx.db.commit()
    return {"id": c.id, "name": c.name}


# --- Residents and leases ------------------------------------------------------------------
class ResidentIn(BaseModel):
    property_id: int
    full_name: str = Field(min_length=2, max_length=160)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=254)
    resident_type: str = Field(default="tenant", pattern="^(tenant|owner|family)$")
    notes: str = Field(default="", max_length=500)

    @field_validator("full_name", "phone", "email")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()


class LeaseIn(BaseModel):
    unit_id: int
    resident_id: int
    reference: str = Field(default="", max_length=40)
    start_date: date
    end_date: date | None = None


class LeaseEnd(BaseModel):
    end_date: date


@router.get("/residents")
async def search_residents(q: str = Query("", max_length=80), property_id: str = "", page: int = Query(1, ge=1),
                           ctx: Ctx = Depends(get_ctx)):
    """Search by name, phone, email or unit - used by the call logging form."""
    ctx.actor.require("residents.view")
    scope = _scope(ctx)
    if pids := id_list(property_id, "property"):  # one property or several
        for pid in pids:
            ctx.actor.require_property(pid)
        scope = set(pids)
    base = (select(Resident, Unit, Lease, Property).join(Property, Property.id == Resident.property_id)
            .outerjoin(Lease, and_(Lease.resident_id == Resident.id, Lease.status == "active"))
            .outerjoin(Unit, Unit.id == Lease.unit_id).where(Resident.property_id.in_(scope)))
    if q.strip():
        like = f"%{q.strip()}%"
        base = base.where(or_(Resident.full_name.ilike(like), Resident.phone.ilike(like), Resident.email.ilike(like), Unit.code.ilike(like)))
    total = await ctx.db.scalar(select(func.count()).select_from(base.with_only_columns(Resident.id).subquery()))
    rows = (await ctx.db.execute(base.order_by(Resident.full_name, Unit.code).offset((page - 1) * 25).limit(25))).all()
    return {"total": total or 0, "items": [{
        "id": r.id, "name": r.full_name, "phone": r.phone, "email": r.email, "type": r.resident_type,
        "property": {"id": p.id, "name": p.name, "code": p.code},
        "unit": {"id": u.id, "code": u.code} if u else None,
        "lease": {"id": lease.id, "reference": lease.reference, "start_date": lease.start_date, "end_date": lease.end_date} if lease else None}
        for r, u, lease, p in rows]}


@router.get("/residents/{resident_id}")
async def resident_profile(resident_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.view")
    r = await ctx.db.get(Resident, resident_id)
    if not r or not ctx.actor.can_access_property(r.property_id):
        raise not_found("Resident")
    p = await ctx.db.get(Property, r.property_id)
    leases = (await ctx.db.execute(select(Lease, Unit).join(Unit, Unit.id == Lease.unit_id).where(Lease.resident_id == r.id)
                                   .order_by(Lease.start_date.desc()))).all()
    tickets = (await ctx.db.execute(select(Ticket.number, Ticket.subject, Ticket.status, Ticket.priority, Ticket.sentiment, Ticket.created_at)
                                    .where(Ticket.resident_id == r.id).order_by(Ticket.created_at.desc()).limit(50))).all()
    sentiments = [s for *_, s, _ in tickets if s]
    neg = sum(1 for s in sentiments if s == "Negative")
    return {"id": r.id, "name": r.full_name, "phone": r.phone, "email": r.email, "type": r.resident_type, "notes": r.notes,
            "property": {"id": p.id, "name": p.name, "code": p.code},
            "leases": [{"id": lease.id, "reference": lease.reference, "unit": {"id": u.id, "code": u.code}, "status": lease.status,
                        "start_date": lease.start_date, "end_date": lease.end_date} for lease, u in leases],
            "tickets": [{"number": n, "subject": s, "status": STATUS_LABEL[st], "priority": pr, "sentiment": se, "created_at": c}
                        for n, s, st, pr, se, c in tickets],
            "sentiment_summary": {"analysed": len(sentiments), "negative": neg,
                                  "negative_share": round(neg / len(sentiments), 3) if sentiments else None}}


@router.post("/residents", status_code=201)
async def create_resident(body: ResidentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    ctx.actor.require_property(body.property_id)
    dup = await ctx.db.scalar(select(Resident.id).where(Resident.property_id == body.property_id,
                                                         func.lower(Resident.full_name) == body.full_name.lower(),
                                                         Resident.phone == body.phone))
    if dup:
        raise conflict("A resident with this name and phone number already exists at this property.", "DUPLICATE_RESIDENT")
    r = Resident(**body.model_dump())
    ctx.db.add(r)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "resident.create", "resident", r.id, f"Resident added: {r.full_name}")
    await ctx.db.commit()
    return {"id": r.id, "name": r.full_name}


@router.put("/residents/{resident_id}")
async def update_resident(resident_id: int, body: ResidentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    r = await ctx.db.get(Resident, resident_id)
    if not r or not ctx.actor.can_access_property(r.property_id):
        raise not_found("Resident")
    if body.property_id != r.property_id:
        raise invalid("A resident cannot be moved to another property. Add them at the new property instead.")
    before = {k: getattr(r, k) for k in ("full_name", "phone", "email", "resident_type", "notes")}
    for k, v in body.model_dump(exclude={"property_id"}).items():
        setattr(r, k, v)
    await audit(ctx.db, ctx.actor, "resident.update", "resident", r.id, f"Resident updated: {r.full_name}", before,
                {k: getattr(r, k) for k in before})
    await ctx.db.commit()
    return {"id": r.id}


@router.post("/leases", status_code=201)
async def create_lease(body: LeaseIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    unit = await ctx.db.get(Unit, body.unit_id)
    res = await ctx.db.get(Resident, body.resident_id)
    if not unit or not res or not ctx.actor.can_access_property(unit.property_id):
        raise not_found("Unit or resident")
    if unit.property_id != res.property_id:
        raise invalid("The resident and unit must be at the same property.")
    if body.end_date and body.end_date < body.start_date:
        raise invalid("The end date must be after the start date.")
    prop = await ctx.db.get(Property, unit.property_id)
    ref = body.reference.strip().upper() or f"L-{prop.code}-{unit.code}-{body.start_date:%Y%m}"
    if await ctx.db.scalar(select(Lease.id).where(Lease.reference == ref)):
        raise conflict("A lease with this reference already exists.")
    lease = Lease(reference=ref, unit_id=unit.id, resident_id=res.id, start_date=body.start_date, end_date=body.end_date, status="active")
    ctx.db.add(lease)
    unit.status = "occupied"
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "lease.create", "lease", lease.id, f"Lease {ref}: {res.full_name} in {unit.code}")
    await ctx.db.commit()
    return {"id": lease.id, "reference": ref}


@router.post("/leases/{lease_id}/end")
async def end_lease(lease_id: int, body: LeaseEnd, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("residents.manage")
    lease = await ctx.db.get(Lease, lease_id)
    unit = await ctx.db.get(Unit, lease.unit_id) if lease else None
    if not lease or not unit or not ctx.actor.can_access_property(unit.property_id):
        raise not_found("Lease")
    if body.end_date < lease.start_date:
        raise invalid("The end date must be after the start date.")
    lease.end_date, lease.status = body.end_date, "ended"
    await audit(ctx.db, ctx.actor, "lease.end", "lease", lease.id, f"Lease {lease.reference} ended")
    await ctx.db.commit()
    return {"id": lease.id, "status": lease.status}
