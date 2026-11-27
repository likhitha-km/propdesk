"""Rule 5 of the multi-tenant standard: a new customer = a new database + one Licence Registry entry.
Existing customers are never touched."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from app.config import get_settings
from app.core.errors import conflict, invalid
from app.core.permissions import default_roles
from app.core.security import hash_password
from app.db.migrate import create_database, upgrade_customer
from app.db.registry import Account, Customer, Licence, Membership, registry_session
from app.db.tenant import tenant_session
from app.models import Category, Department, DeclineReason, OrgSettings, Role, SlaPolicy, User

ALL_MODULES = ["helpdesk", "ai", "reports", "migration"]

DEFAULT_DEPARTMENTS = ["Helpdesk", "Maintenance", "Accounts", "Leasing", "Management"]
DEFAULT_CATEGORIES = [
    # (name, description, department, default priority, sub-categories [(name, description)])
    ("Maintenance", "repairs to the home or building such as plumbing, electrical, appliances or lifts", "Maintenance", "Normal",
     [("Plumbing", "water leaks, blocked drains, taps or toilets"), ("Electrical", "power, lights, switches or sockets"),
      ("Appliances", "a broken appliance supplied with the home"), ("Lift", "a lift or elevator not working")]),
    ("Billing", "rent, maintenance charges, invoices, payments or deposits", "Accounts", "Normal", []),
    ("Leasing", "a lease, renewal, move-in or move-out", "Leasing", "Normal", []),
    ("Complaint", "a complaint about neighbours, noise, staff or service", "Management", "High", []),
    ("General", "a general enquiry or request", "Helpdesk", "Low", []),
]
DEFAULT_SLA = {"Urgent": (30, 240), "High": (60, 480), "Normal": (240, 1440), "Low": (480, 4320)}
DEFAULT_DECLINE_REASONS = ["Outside my skills or responsibilities", "Currently handling other urgent work", "Not available during the required time",
                           "Wrong category - needs a different team", "Need more information from the resident"]


@dataclass
class NewCustomer:
    id: str
    name: str
    short_name: str
    region: str
    timezone: str
    plan: str
    valid_from: date
    valid_until: date
    max_sites: int
    max_users: int
    modules: list[str]
    admin_email: str
    admin_name: str
    admin_password: str


async def seed_defaults(database_name: str, org_name: str, timezone_: str, *, categories=DEFAULT_CATEGORIES, departments=DEFAULT_DEPARTMENTS) -> None:
    async with await tenant_session(database_name) as db:
        if await db.get(OrgSettings, 1):
            return
        db.add(OrgSettings(id=1, org_name=org_name, timezone=timezone_))
        for r in default_roles():
            db.add(Role(**r))
        depts = {}
        for d in departments:
            dep = Department(name=d)
            db.add(dep)
            depts[d] = dep
        await db.flush()
        for i, (name, desc, dept, prio, subs) in enumerate(categories):
            c = Category(name=name, description=desc, department_id=depts[dept].id if dept in depts else None, default_priority=prio, sort_order=i)
            db.add(c)
            await db.flush()
            for j, sub in enumerate(subs):
                sname, sdesc = sub[0], sub[1]
                sprio = sub[2] if len(sub) > 2 else ""
                db.add(Category(name=sname, description=sdesc, parent_id=c.id, department_id=c.department_id, default_priority=sprio or prio, sort_order=j))
        for p, (resp, res) in DEFAULT_SLA.items():
            db.add(SlaPolicy(category_id=None, priority=p, respond_mins=resp, resolve_mins=res))
        for label in DEFAULT_DECLINE_REASONS:
            db.add(DeclineReason(label=label))
        await db.commit()


async def provision(c: NewCustomer, *, seed: bool = True, categories=None, departments=None) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9]{1,30}", c.id):
        raise invalid("Organisation id must be lower-case letters and digits.")
    if set(c.modules) - set(ALL_MODULES):
        raise invalid("Unknown module.")
    db_name = f"{get_settings().customer_db_prefix}{c.id}"
    async with registry_session() as reg:
        if await reg.get(Customer, c.id):
            raise conflict("An organisation with this id already exists.")
        reg.add(Customer(id=c.id, name=c.name, short_name=c.short_name, region=c.region, database_name=db_name, timezone=c.timezone))
        await reg.flush()
        reg.add(Licence(customer_id=c.id, plan=c.plan, valid_from=c.valid_from, valid_until=c.valid_until, max_sites=c.max_sites,
                        max_users=c.max_users, modules=c.modules, is_current=True))
        await reg.commit()
    await create_database(db_name)
    await upgrade_customer(db_name)
    if seed:
        await seed_defaults(db_name, c.name, c.timezone, categories=categories or DEFAULT_CATEGORIES, departments=departments or DEFAULT_DEPARTMENTS)
    await add_admin(c.id, db_name, c.admin_email, c.admin_name, c.admin_password)


async def add_admin(customer_id: str, db_name: str, email: str, name: str, password: str) -> None:
    email = email.strip().lower()
    async with registry_session() as reg:
        acc = await reg.scalar(select(Account).where(Account.email == email))
        if not acc:
            acc = Account(email=email, password_hash=hash_password(password), full_name=name)
            reg.add(acc)
            await reg.flush()
        if not await reg.get(Membership, (acc.id, customer_id)):
            reg.add(Membership(account_id=acc.id, customer_id=customer_id))
        await reg.commit()
        account_id = acc.id
    async with await tenant_session(db_name) as db:
        if await db.scalar(select(User.id).where(User.email == email)):
            return
        role = await db.scalar(select(Role).where(Role.is_protected.is_(True)).limit(1))
        db.add(User(account_id=account_id, email=email, full_name=name, role_id=role.id, title="Administrator"))
        await db.commit()
