"""Sign-in. The customer is identified from the account's memberships in the Licence Registry."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from app.config import get_settings
from app.core import cache
from app.core.deps import SessionInfo, client_ip, get_session, licence_status, load_actor, CustomerInfo
from app.core.errors import AppError, invalid
from app.core.permissions import PERMISSIONS
from app.core.security import hash_password, new_token, password_problem, token_hash, verify_password
from app.db.registry import Account, AuthEvent, AuthSession, Customer, Membership, registry_session
from app.db.tenant import tenant_session
from app.models import Department, OrgSettings, User

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class SwitchIn(BaseModel):
    customer_id: str = Field(max_length=40)


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


def _set_cookies(resp: Response, token: str, csrf: str) -> None:
    s = get_settings()
    age = s.session_ttl_hours * 3600
    resp.set_cookie(s.session_cookie, token, max_age=age, httponly=True, secure=s.cookie_secure, samesite="lax", path="/")
    resp.set_cookie(s.csrf_cookie, csrf, max_age=age, httponly=False, secure=s.cookie_secure, samesite="lax", path="/")


async def _memberships(account_id) -> list[dict]:
    async with registry_session() as s:
        rows = (await s.execute(select(Customer).join(Membership, Membership.customer_id == Customer.id)
                                .where(Membership.account_id == account_id).order_by(Customer.name))).scalars().all()
    out = []
    for c in rows:
        _, lic = await licence_status(c.id)
        out.append({"id": c.id, "name": c.name, "short_name": c.short_name, "licence_valid": bool(lic.get("valid"))})
    return out


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response):
    s = get_settings()
    email = body.email.strip().lower()
    ip = client_ip(request)
    rl_key = f"rl:login:{ip}:{email}"
    if await cache.incr_window(rl_key, s.login_rate_window_s) > s.login_rate_limit:
        raise AppError(429, "TOO_MANY_ATTEMPTS", "Too many sign-in attempts. Please wait a few minutes and try again.")
    now = datetime.now(timezone.utc)
    async with registry_session() as db:
        acc = await db.scalar(select(Account).where(Account.email == email))
        if acc and acc.locked_until and acc.locked_until > now:
            db.add(AuthEvent(account_id=acc.id, email=email, event="locked", ip=ip))
            await db.commit()
            raise AppError(423, "ACCOUNT_LOCKED", "This account is temporarily locked after repeated failed sign-ins. Try again later.")
        ok = verify_password(body.password, acc.password_hash if acc else None)
        if not acc or not ok or not acc.is_active:
            if acc:
                acc.failed_attempts += 1
                if acc.failed_attempts >= s.lockout_threshold:
                    acc.locked_until, acc.failed_attempts = now + timedelta(minutes=s.lockout_minutes), 0
            db.add(AuthEvent(account_id=acc.id if acc else None, email=email, event="failed", ip=ip))
            await db.commit()
            raise AppError(401, "BAD_CREDENTIALS", "The email or password is incorrect.")
        members = (await db.scalars(select(Membership.customer_id).where(Membership.account_id == acc.id))).all()
        customer_id = members[0] if len(members) >= 1 else None
        if not members and not acc.is_platform_admin:
            raise AppError(403, "NO_ORGANISATION", "Your account is not linked to any organisation yet.")
        token, csrf = new_token(), new_token()
        db.add(AuthSession(token_hash=token_hash(token), account_id=acc.id, customer_id=customer_id, csrf_token=csrf, ip=ip,
                           user_agent=request.headers.get("user-agent", "")[:300], expires_at=now + timedelta(hours=s.session_ttl_hours)))
        acc.failed_attempts, acc.locked_until, acc.last_login_at = 0, None, now
        db.add(AuthEvent(account_id=acc.id, email=email, event="login", ip=ip))
        await db.commit()
    await cache.delete(rl_key)
    _set_cookies(response, token, csrf)
    return {"ok": True, "must_change_password": acc.must_change_password}


@router.post("/logout")
async def logout(response: Response, session: SessionInfo = Depends(get_session)):
    async with registry_session() as db:
        await db.execute(update(AuthSession).where(AuthSession.token_hash == session.token_hash).values(revoked_at=datetime.now(timezone.utc)))
        db.add(AuthEvent(account_id=session.account_id, email=session.email, event="logout"))
        await db.commit()
    await cache.delete(f"sess:{session.token_hash}")
    s = get_settings()
    response.delete_cookie(s.session_cookie, path="/")
    response.delete_cookie(s.csrf_cookie, path="/")
    return {"ok": True}


@router.get("/me")
async def me(request: Request, session: SessionInfo = Depends(get_session)):
    memberships = await _memberships(session.account_id)
    out = {"account": {"email": session.email, "name": session.full_name, "is_platform_admin": session.is_platform_admin,
                       "must_change_password": session.must_change_password},
           "memberships": memberships, "organisation": None, "licence": None, "user": None,
           "permission_catalogue": [{"key": k, "group": g, "label": lab} for k, g, lab in PERMISSIONS]}
    if not session.customer_id:
        return out
    cust, lic = await licence_status(session.customer_id)
    if not cust:
        return out
    out["organisation"] = {"id": cust.id, "name": cust.name, "short_name": cust.short_name, "timezone": cust.timezone}
    out["licence"] = {k: lic.get(k) for k in ("valid", "plan", "valid_until", "days_left", "modules", "reason", "max_sites", "max_users")}
    if not lic.get("valid"):
        return out
    async with await tenant_session(cust.database_name) as db:
        actor = await load_actor(db, session.account_id, CustomerInfo(cust.id, cust.name, cust.short_name, cust.database_name, cust.timezone, lic),
                                 client_ip(request))
        if actor:
            settings = await db.get(OrgSettings, 1)
            dept = await db.get(Department, actor.department_id) if actor.department_id else None
            profile = await db.get(User, actor.user_id)
            out["user"] = {"id": actor.user_id, "name": actor.full_name, "email": actor.email, "role": actor.role_name,
                           "permissions": sorted(actor.permissions), "scope_all": actor.scope_all, "property_ids": sorted(actor.property_ids),
                           "department": dept.name if dept else None, "availability": profile.availability,
                           "availability_until": profile.availability_until.isoformat() if profile.availability_until else None}
            if settings:
                out["organisation"]["at_risk_percent"] = settings.at_risk_percent
    return out


@router.post("/switch")
async def switch(body: SwitchIn, session: SessionInfo = Depends(get_session)):
    """Moves the session to another organisation the account belongs to (validated against the registry)."""
    async with registry_session() as db:
        member = await db.scalar(select(Membership).where(Membership.account_id == session.account_id, Membership.customer_id == body.customer_id))
        if not member:
            raise AppError(403, "NOT_A_MEMBER", "Your account does not belong to that organisation.")
        await db.execute(update(AuthSession).where(AuthSession.token_hash == session.token_hash).values(customer_id=body.customer_id))
        await db.commit()
    await cache.delete(f"sess:{session.token_hash}")
    return {"ok": True}


@router.post("/password")
async def change_password(body: PasswordIn, session: SessionInfo = Depends(get_session)):
    problem = password_problem(body.new_password)
    if problem:
        raise invalid(problem)
    async with registry_session() as db:
        acc = await db.get(Account, session.account_id)
        if not acc or not verify_password(body.current_password, acc.password_hash):
            raise invalid("Your current password is incorrect.")
        acc.password_hash, acc.must_change_password = hash_password(body.new_password), False
        # Sign out every other session.
        await db.execute(update(AuthSession).where(AuthSession.account_id == acc.id, AuthSession.token_hash != session.token_hash,
                                                   AuthSession.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))
        db.add(AuthEvent(account_id=acc.id, email=acc.email, event="password_changed"))
        await db.commit()
    await cache.delete(f"sess:{session.token_hash}")
    return {"ok": True}
