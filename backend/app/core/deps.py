"""Request context: Login -> Identify customer -> Check licence -> Use that customer's database only.

Every customer-scoped endpoint depends on `get_ctx`, which:
  1. resolves the session from the httpOnly cookie (never from request input),
  2. takes the customer id from the session,
  3. checks the licence in the Licence Registry on every request (cached 60 s),
  4. opens a session on that customer's database and loads the staff profile,
     role permissions and the properties the user may access.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import AsyncIterator

from fastapi import Depends, Request
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core import cache
from app.core.errors import AppError, forbidden
from app.core.security import same, token_hash
from app.db.registry import Account, AuthSession, Customer, Licence, registry_session
from app.db.tenant import tenant_session
from app.models import AuditLog, Property, Ticket, User, UserProperty

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class SessionInfo:
    token_hash: str
    account_id: uuid.UUID
    customer_id: str | None
    csrf: str
    email: str
    full_name: str
    is_platform_admin: bool
    must_change_password: bool


@dataclass
class CustomerInfo:
    id: str
    name: str
    short_name: str
    database_name: str
    timezone: str
    licence: dict


@dataclass
class Actor:
    user_id: int
    full_name: str
    email: str
    role_id: int
    role_name: str
    permissions: frozenset[str]
    scope_all: bool
    property_ids: frozenset[int]
    department_id: int | None
    customer: CustomerInfo
    ip: str = ""

    def can(self, perm: str) -> bool:
        return perm in self.permissions

    def require(self, perm: str, message: str | None = None) -> None:
        if perm not in self.permissions:
            raise forbidden(message or "Your role does not allow this.")

    def can_access_property(self, property_id: int | None) -> bool:
        return property_id is not None and property_id in self.property_ids

    def require_property(self, property_id: int | None) -> None:
        if not self.can_access_property(property_id):
            raise forbidden("You do not have access to this property.")


@dataclass
class Ctx:
    actor: Actor
    db: AsyncSession
    extra: dict = field(default_factory=dict)


def client_ip(request: Request) -> str:
    return (request.client.host if request.client else "")[:64]


async def _load_session(token: str) -> SessionInfo | None:
    th = token_hash(token)
    cached = await cache.get_json(f"sess:{th}")
    if cached:
        if datetime.fromisoformat(cached["expires_at"]) > datetime.now(timezone.utc):
            return SessionInfo(th, uuid.UUID(cached["account_id"]), cached["customer_id"], cached["csrf"], cached["email"],
                               cached["full_name"], cached["is_platform_admin"], cached["must_change_password"])
        return None
    async with registry_session() as s:
        row = (await s.execute(
            select(AuthSession, Account).join(Account, Account.id == AuthSession.account_id)
            .where(AuthSession.token_hash == th, AuthSession.revoked_at.is_(None),
                   AuthSession.expires_at > datetime.now(timezone.utc), Account.is_active.is_(True)))).first()
    if not row:
        return None
    sess, acc = row
    info = SessionInfo(th, acc.id, sess.customer_id, sess.csrf_token, acc.email, acc.full_name, acc.is_platform_admin, acc.must_change_password)
    await cache.set_json(f"sess:{th}", {"account_id": str(acc.id), "customer_id": sess.customer_id, "csrf": sess.csrf_token,
                                        "email": acc.email, "full_name": acc.full_name, "is_platform_admin": acc.is_platform_admin,
                                        "must_change_password": acc.must_change_password, "expires_at": sess.expires_at.isoformat()}, 60)
    return info


async def get_session(request: Request) -> SessionInfo:
    token = request.cookies.get(get_settings().session_cookie)
    info = await _load_session(token) if token else None
    if not info:
        raise AppError(401, "NOT_SIGNED_IN", "Please sign in.")
    if request.method in UNSAFE:
        header = request.headers.get("x-csrf-token", "")
        if not header or not same(header, info.csrf):
            raise AppError(403, "CSRF", "Your session could not be verified. Refresh the page and try again.")
    return info


async def licence_status(customer_id: str) -> tuple[Customer | None, dict]:
    key = f"lic:{customer_id}"
    cached = await cache.get_json(key)
    if cached:
        c = cached["customer"]
        return Customer(**c), cached["licence"]
    async with registry_session() as s:
        cust = await s.get(Customer, customer_id)
        lic = await s.scalar(select(Licence).where(Licence.customer_id == customer_id, Licence.is_current.is_(True)))
    if not cust:
        return None, {"valid": False, "reason": "This organisation is not registered."}
    today = date.today()
    if not lic:
        info = {"valid": False, "reason": "No licence is registered for this organisation."}
    else:
        days_left = (lic.valid_until - today).days
        valid = cust.status == "active" and lic.valid_from <= today <= lic.valid_until
        info = {"valid": valid, "plan": lic.plan, "valid_from": lic.valid_from.isoformat(), "valid_until": lic.valid_until.isoformat(),
                "days_left": days_left, "max_sites": lic.max_sites, "max_users": lic.max_users, "modules": list(lic.modules),
                "reason": "" if valid else (f"The licence for {cust.name} ended on {lic.valid_until:%d %b %Y}. All sites are blocked until it is renewed."
                                            if lic.valid_until < today else f"{cust.name} is not active.")}
    await cache.set_json(key, {"customer": {"id": cust.id, "name": cust.name, "short_name": cust.short_name, "region": cust.region,
                                             "database_name": cust.database_name, "timezone": cust.timezone, "status": cust.status},
                               "licence": info}, 60)
    return cust, info


async def load_actor(db: AsyncSession, account_id: uuid.UUID, customer: CustomerInfo, ip: str = "") -> Actor | None:
    user = await db.scalar(select(User).where(User.account_id == account_id, User.active.is_(True)))
    if not user:
        return None
    role = user.role
    if role.property_scope == "all":
        pids = (await db.scalars(select(Property.id).where(Property.active.is_(True)))).all()
    else:
        pids = (await db.scalars(select(UserProperty.property_id).where(UserProperty.user_id == user.id))).all()
    return Actor(user.id, user.full_name, user.email, role.id, role.name, frozenset(role.permissions), role.property_scope == "all",
                 frozenset(pids), user.department_id, customer, ip)


async def get_ctx(request: Request, session: SessionInfo = Depends(get_session)) -> AsyncIterator[Ctx]:
    if not session.customer_id:
        raise AppError(403, "NO_ORGANISATION", "Choose an organisation to continue.")
    cust, lic = await licence_status(session.customer_id)
    if not cust:
        raise AppError(403, "NO_ORGANISATION", "This organisation is not registered.")
    if not lic.get("valid"):
        raise AppError(403, "LICENCE_EXPIRED", lic.get("reason") or "The licence is not active.")
    info = CustomerInfo(cust.id, cust.name, cust.short_name, cust.database_name, cust.timezone, lic)
    db = await tenant_session(cust.database_name)
    try:
        actor = await load_actor(db, session.account_id, info, client_ip(request))
        if not actor:
            raise AppError(403, "NO_ACCESS", f"Your account does not have access to {cust.name}.")
        yield Ctx(actor, db)
    finally:
        await db.close()


def require_module(ctx: Ctx, module: str) -> None:
    if module not in ctx.actor.customer.licence.get("modules", []):
        raise AppError(403, "MODULE_NOT_LICENSED", "This feature is not included in your organisation's licence.")


def ticket_visibility(actor: Actor):
    """SQL filter for tickets the actor may see. Always applied server-side."""
    in_scope = Ticket.property_id.in_(actor.property_ids or {-1})
    if actor.can("tickets.view_all"):
        return in_scope
    mine = or_(Ticket.assignee_id == actor.user_id, Ticket.backup_assignee_id == actor.user_id, Ticket.created_by_id == actor.user_id)
    if actor.department_id:
        mine = or_(mine, and_(Ticket.assignee_id.is_(None), Ticket.department_id == actor.department_id))
    return and_(in_scope, mine)


async def audit(db: AsyncSession, actor: Actor | None, action: str, entity: str, entity_id: object = "", summary: str = "",
                before: dict | None = None, after: dict | None = None) -> None:
    db.add(AuditLog(actor_id=actor.user_id if actor else None, action=action, entity=entity, entity_id=str(entity_id),
                    summary=summary[:300], before=before, after=after, ip=actor.ip if actor else ""))
