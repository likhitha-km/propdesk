"""Platform console: customers and licences (Licence Registry only, no customer business data)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, update

from app.core import cache
from app.core.deps import SessionInfo, get_session, licence_status
from app.core.errors import forbidden, invalid, not_found
from app.core.security import password_problem
from app.db.registry import Customer, Licence, Membership, registry_session
from app.db.tenant import tenant_session
from app.models import Property, User
from app.provisioning import ALL_MODULES, NewCustomer, provision

router = APIRouter(prefix="/platform", tags=["platform"])


async def platform_admin(session: SessionInfo = Depends(get_session)) -> SessionInfo:
    if not session.is_platform_admin:
        raise forbidden("Only platform administrators can do this.")
    return session


class LicenceIn(BaseModel):
    plan: str = Field(min_length=2, max_length=40)
    valid_from: date
    valid_until: date
    max_sites: int = Field(ge=1, le=10000)
    max_users: int = Field(ge=1, le=100000)
    modules: list[str]


class CustomerIn(LicenceIn):
    id: str = Field(pattern=r"^[a-z][a-z0-9]{1,30}$")
    name: str = Field(min_length=2, max_length=160)
    short_name: str = Field(min_length=1, max_length=8)
    region: str = Field(default="", max_length=120)
    timezone: str = "Asia/Kolkata"
    admin_email: EmailStr
    admin_name: str = Field(min_length=2, max_length=160)
    admin_password: str = Field(max_length=128)


@router.get("/customers")
async def customers(_: SessionInfo = Depends(platform_admin)):
    async with registry_session() as reg:
        rows = (await reg.scalars(select(Customer).order_by(Customer.name))).all()
        members = dict((await reg.execute(select(Membership.customer_id, func.count()).group_by(Membership.customer_id))).all())
    out = []
    for c in rows:
        _, lic = await licence_status(c.id)
        usage = {"properties": None, "active_staff": None}
        try:
            async with await tenant_session(c.database_name) as db:
                usage = {"properties": await db.scalar(select(func.count()).select_from(Property).where(Property.active.is_(True))),
                         "active_staff": await db.scalar(select(func.count()).select_from(User).where(User.active.is_(True)))}
        except Exception:  # noqa: BLE001 - a customer database being unavailable must not break the console
            pass
        out.append({"id": c.id, "name": c.name, "short_name": c.short_name, "region": c.region, "status": c.status, "timezone": c.timezone,
                    "licence": lic, "sign_ins": members.get(c.id, 0), "usage": usage})
    return out


def _check_licence(body: LicenceIn) -> None:
    if body.valid_until < body.valid_from:
        raise invalid("The licence must end after it starts.")
    if set(body.modules) - set(ALL_MODULES) or "helpdesk" not in body.modules:
        raise invalid("Choose valid modules; the helpdesk module is always included.")


@router.post("/customers", status_code=201)
async def create_customer(body: CustomerIn, _: SessionInfo = Depends(platform_admin)):
    _check_licence(body)
    if problem := password_problem(body.admin_password):
        raise invalid(problem)
    await provision(NewCustomer(id=body.id, name=body.name, short_name=body.short_name.upper(), region=body.region, timezone=body.timezone,
                                plan=body.plan, valid_from=body.valid_from, valid_until=body.valid_until, max_sites=body.max_sites,
                                max_users=body.max_users, modules=body.modules, admin_email=str(body.admin_email), admin_name=body.admin_name,
                                admin_password=body.admin_password))
    return {"id": body.id}


@router.put("/customers/{customer_id}/licence")
async def renew(customer_id: str, body: LicenceIn, _: SessionInfo = Depends(platform_admin)):
    _check_licence(body)
    async with registry_session() as reg:
        if not await reg.get(Customer, customer_id):
            raise not_found("Organisation")
        await reg.execute(update(Licence).where(Licence.customer_id == customer_id).values(is_current=False))
        reg.add(Licence(customer_id=customer_id, is_current=True, **body.model_dump()))
        await reg.commit()
    await cache.delete(f"lic:{customer_id}")
    _, lic = await licence_status(customer_id)
    return lic
