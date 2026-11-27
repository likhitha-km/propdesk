"""Demo organisations for review and testing.

* lakeview   - Lakeview Community Management. Property SOR (Sorrel Oaks Residency) is the
               company's sample property: its staff, categories, units and residents are
               taken from Sample_Tickets.csv, and the ticket history is loaded through the
               real migration utility. A second property (MGA) shows multi-property access.
* harbourline - a second organisation (own database) with the generic starter categories and
               renamed roles, used to prove isolation and configurable roles.
* skyline    - an organisation whose licence has expired (sign-in is blocked).

All demo sign-ins use the password printed at the end. Names, phone numbers and emails
are fictitious demo data.
"""
from __future__ import annotations

import csv
import hashlib
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import delete, select

from app.config import BACKEND_DIR, get_settings
from app.core import cache
from app.core.security import hash_password
from app.db import migrate
from app.db.registry import Account, AuthSession, Customer, Licence, Membership, registry_session
from app.db.tenant import dispose_tenants, tenant_session
from app.models import (AllocationRule, Category, CommonArea, Department, Lease, Property, Resident, Role, SlaPolicy, Unit, User,
                        UserProperty, UserSkill)
from app.provisioning import ALL_MODULES, NewCustomer, provision

DEMO_PASSWORD = "PropDesk@2026"
SAMPLE = Path(BACKEND_DIR).parent.parent / "Sample_Tickets.csv"

LAKEVIEW_DEPARTMENTS = ["Helpdesk", "Management", "Maintenance", "Housekeeping", "Security", "Amenities", "IT & Access",
                        "Lift Maintenance", "STP Operations", "Civil Works"]
# (category, description, department, default priority, [(sub, description, default priority)])
LAKEVIEW_CATEGORIES = [
    ("Plumbing", "water supply, leaks, drains, toilets or geysers", "Maintenance", "Normal", [
        ("Water leakage", "a water leak, dripping pipe or flooding", "High"), ("Drain / toilet blockage", "a blocked drain, toilet or sink", "Normal"),
        ("No water supply", "no water supply or low water pressure", "High"), ("Geyser / water heater", "a geyser or hot water heater", "Normal")]),
    ("Electrical", "electricity, wiring, lights and power backup", "Maintenance", "Normal", [
        ("Power outage in flat", "a power cut or no electricity in the flat", "High"),
        ("Switch / socket / MCB fault", "a faulty switch, socket, MCB or wiring", "Normal"),
        ("Common area lighting", "lights in staircases, corridors or common areas", "Normal"),
        ("DG backup failure", "the diesel generator power backup", "High")]),
    ("Lift", "lifts and elevators", "Lift Maintenance", "High", [
        ("Lift breakdown", "a lift or elevator not working", "High"), ("Lift noise / jerk", "a noisy or jerking lift", "Normal"),
        ("Passenger trapped in lift", "a person trapped inside a lift", "Urgent")]),
    ("Housekeeping", "cleaning, garbage and pest control", "Housekeeping", "Low", [
        ("Common area cleaning", "cleaning of corridors, lobby or common areas", "Low"),
        ("Garbage collection missed", "garbage or waste not collected", "Normal"),
        ("Pest control", "cockroaches, rats, mosquitoes or pests", "Normal")]),
    ("Security", "gate, visitors, parking and safety", "Security", "Normal", [
        ("Visitor / gate entry issue", "the main gate, boom barrier or visitor entry", "High"),
        ("Parking dispute", "a vehicle parked wrongly or blocking another car", "Normal")]),
    ("Amenities", "clubhouse, gym and swimming pool", "Amenities", "Low", [
        ("Swimming pool", "the swimming pool water or pool area", "Normal"), ("Gym equipment", "broken gym equipment", "Low"),
        ("Clubhouse booking", "booking the clubhouse or party hall", "Low")]),
    ("Civil & Carpentry", "walls, tiles, doors, windows and woodwork", "Civil Works", "Low", [
        ("Seepage / dampness", "damp walls, seepage or water marks", "Normal"), ("Tile / plaster crack", "cracked tiles, plaster or walls", "Low")]),
    ("Water quality & STP", "drinking water quality and the sewage treatment plant", "STP Operations", "High", [
        ("Water quality / smell", "dirty, yellow or smelly tap water", "High"), ("STP odour", "sewage treatment plant bad smell", "Normal")]),
    ("Intercom & Access", "intercom, doorbells, access cards and RFID", "IT & Access", "Normal", [
        ("Intercom not working", "an intercom or doorbell not working", "Normal"), ("Access card / RFID", "an access card, RFID tag or fob", "Normal")]),
    ("General", "a general enquiry, information request or anything else", "Helpdesk", "Low", []),
]
# Most common targets in the sample ticket log (minutes); editable under Settings -> Service levels.
LAKEVIEW_SLA = {None: {"Urgent": (15, 120), "High": (30, 480), "Normal": (120, 2880), "Low": (240, 4320)},
                "Lift": {"Urgent": (5, 60), "High": (15, 240)}, "Security": {"High": (15, 120)}}

# Staff seen in the sample log: name, title, department, skills, properties
SOR_STAFF = [
    ("Venkatesh B", "", "Maintenance", ["Plumbing"], ["SOR"]),
    ("Mahesh Naik", "", "Maintenance", ["Plumbing"], ["SOR"]),
    ("Anil Kumar", "", "Maintenance", ["Plumbing", "Water quality & STP"], ["SOR"]),
    ("Imran Pasha", "", "Maintenance", ["Electrical", "Plumbing"], ["SOR"]),
    ("Raju Shivanna", "", "Maintenance", ["Electrical"], ["SOR"]),
    ("Naveen Kumar", "", "Maintenance", ["Electrical"], ["SOR", "MGA"]),
    ("Manjunath R", "", "Maintenance", ["Lift", "Electrical", "Plumbing"], ["SOR"]),
    ("Prakash H", "Lift AMC", "Lift Maintenance", ["Lift"], ["SOR", "MGA"]),
    ("Siddaraju", "STP operator", "STP Operations", ["Water quality & STP", "Plumbing"], ["SOR"]),
    ("Lakshmi Devi", "", "Housekeeping", ["Housekeeping", "Amenities"], ["SOR"]),
    ("Gowramma K", "", "Housekeeping", ["Housekeeping"], ["SOR"]),
    ("Shivu", "Pest control vendor", "Housekeeping", ["Housekeeping"], ["SOR", "MGA"]),
    ("Kiran Poojary", "", "Amenities", ["Amenities"], ["SOR"]),
    ("Santosh Thapa", "", "Security", ["Security"], ["SOR"]),
    ("Subhash Rai", "", "Security", ["Security"], ["SOR"]),
    ("Arjun Rao", "IT / intercom", "IT & Access", ["Intercom & Access"], ["SOR", "MGA"]),
    ("Kavya Nair", "", "IT & Access", ["Intercom & Access"], ["SOR"]),
    ("Basavaraj Patil", "", "Civil Works", ["Civil & Carpentry"], ["SOR"]),
    ("Joseph D'Souza", "", "Civil Works", ["Civil & Carpentry", "Amenities"], ["SOR", "MGA"]),
    # Maple Grove only
    ("Suresh Murthy", "", "Maintenance", ["Plumbing", "Electrical"], ["MGA"]),
    ("Farida Begum", "", "Housekeeping", ["Housekeeping", "Amenities"], ["MGA"]),
    ("Ravi Teja", "", "Security", ["Security"], ["MGA"]),
]
SOR_RULES = [  # category, primary, backups
    ("Plumbing", "Venkatesh B", ["Mahesh Naik", "Anil Kumar"]), ("Electrical", "Raju Shivanna", ["Imran Pasha", "Naveen Kumar"]),
    ("Lift", "Prakash H", ["Manjunath R"]), ("Water quality & STP", "Siddaraju", ["Anil Kumar"]),
    ("Security", "Santosh Thapa", ["Subhash Rai"]), ("Intercom & Access", "Arjun Rao", ["Kavya Nair"]),
    ("Housekeeping", "Lakshmi Devi", ["Gowramma K"]), ("Amenities", "Kiran Poojary", ["Lakshmi Devi"]),
    ("Civil & Carpentry", "Basavaraj Patil", ["Joseph D'Souza"]),
]
MGA_RULES = [("Plumbing", "Suresh Murthy", ["Naveen Kumar"]), ("Electrical", "Naveen Kumar", ["Suresh Murthy"]),
             ("Lift", "Prakash H", []), ("Housekeeping", "Farida Begum", ["Shivu"]), ("Security", "Ravi Teja", [])]
SOR_AREAS = ["Basement parking B1", "Basement parking B2", "Clubhouse party hall", "Gym", "Lift A1 (Tower A, passenger)",
             "Lift A2 (Tower A, service)", "Lift B1 (Tower B, passenger)", "Lift B2 (Tower B, service)", "Main gate boom barrier",
             "Overhead tank - Tower A", "Overhead tank - Tower B", "STP - 150 KLD", "Swimming pool", "Tower A lobby", "Tower B lobby", "Terrace garden"]
MGA_AREAS = ["Main gate", "Lift C1", "Lift D1", "Children's play area", "Basement parking", "Block C lobby", "Block D lobby", "Water tank"]
MGA_RESIDENTS = ["Aditi Menon", "Rohit Kulkarni", "Fatima Shaikh", "Sanjay Reddy", "Neha Iyer", "Karan Malhotra", "Pooja Hegde", "Arvind Swamy",
                 "Lavanya Rao", "Mohammed Irfan", "Shalini Gupta", "Varun Desai", "Ishita Bose", "Gautam Nair", "Rekha Pillai", "Tarun Shetty"]


def _db(cid: str) -> str:
    return f"{get_settings().customer_db_prefix}{cid}"


def email_for(name: str, domain: str) -> str:
    base = "".join(ch for ch in name.lower().replace(" ", ".") if ch.isalnum() or ch == ".").strip(".")
    return f"{base}@{domain}"


def phone_for(seed: str) -> str:
    d = f"{int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 10**9:09d}"
    return f"+91 9{d[:4]} {d[4:]}"


async def _account(email: str, name: str, *, platform: bool = False) -> object:
    async with registry_session() as reg:
        acc = await reg.scalar(select(Account).where(Account.email == email))
        if not acc:
            acc = Account(email=email, password_hash=hash_password(DEMO_PASSWORD), full_name=name, is_platform_admin=platform)
            reg.add(acc)
            await reg.commit()
        return acc.id


async def _member(account_id, customer_id: str) -> None:
    async with registry_session() as reg:
        if not await reg.get(Membership, (account_id, customer_id)):
            reg.add(Membership(account_id=account_id, customer_id=customer_id))
            await reg.commit()


async def _add_user(db, customer_id: str, name: str, email: str, role: Role, *, dept=None, title="", props=(), skills=(), availability="available"):
    acc = await _account(email, name)
    await _member(acc, customer_id)
    u = User(account_id=acc, email=email, full_name=name, role_id=role.id, department_id=dept.id if dept else None, title=title,
             phone=phone_for(email), availability=availability)
    db.add(u)
    await db.flush()
    db.add_all([UserProperty(user_id=u.id, property_id=p.id) for p in props])
    db.add_all([UserSkill(user_id=u.id, category_id=c.id) for c in skills])
    return u


async def _reset() -> None:
    s = get_settings()
    async with registry_session() as reg:
        for cid in ("lakeview", "harbourline", "skyline"):
            c = await reg.get(Customer, cid)
            if c:
                await reg.execute(delete(AuthSession).where(AuthSession.customer_id == cid))
                await reg.execute(delete(Membership).where(Membership.customer_id == cid))
                await reg.execute(delete(Licence).where(Licence.customer_id == cid))
                await reg.delete(c)
        await reg.execute(delete(Account).where(Account.email.like("%.example")))
        await reg.commit()
    await dispose_tenants()
    for cid in ("lakeview", "harbourline", "skyline"):
        await migrate.drop_database(f"{s.customer_db_prefix}{cid}")
    for k in ("lakeview", "harbourline", "skyline"):
        await cache.delete(f"lic:{k}")


async def seed_lakeview() -> None:
    today = date.today()
    await provision(NewCustomer(id="lakeview", name="Lakeview Community Management", short_name="LV", region="Bengaluru, India", timezone="Asia/Kolkata",
                                plan="Business", valid_from=today - timedelta(days=200), valid_until=today + timedelta(days=365), max_sites=5,
                                max_users=60, modules=ALL_MODULES, admin_email="meera.krishnan@lakeview.example", admin_name="Meera Krishnan",
                                admin_password=DEMO_PASSWORD), categories=LAKEVIEW_CATEGORIES, departments=LAKEVIEW_DEPARTMENTS)
    async with await tenant_session(_db("lakeview")) as db:
        sor = Property(code="SOR", name="Sorrel Oaks Residency", address="Outer Ring Road, Bellandur", city="Bengaluru", office_phone="+91 80 4111 2200")
        mga = Property(code="MGA", name="Maple Grove Apartments", address="Sarjapur Road, Kaikondrahalli", city="Bengaluru", office_phone="+91 80 4111 3300")
        db.add_all([sor, mga])
        await db.flush()
        roles = {r.name: r for r in (await db.scalars(select(Role))).all()}
        depts = {d.name: d for d in (await db.scalars(select(Department))).all()}
        cats = {c.name: c for c in (await db.scalars(select(Category).where(Category.parent_id.is_(None)))).all()}
        for cat, targets in LAKEVIEW_SLA.items():
            for prio, (resp, res) in targets.items():
                if cat is None:
                    p = await db.scalar(select(SlaPolicy).where(SlaPolicy.category_id.is_(None), SlaPolicy.priority == prio))
                    p.respond_mins, p.resolve_mins = resp, res
                else:
                    db.add(SlaPolicy(category_id=cats[cat].id, priority=prio, respond_mins=resp, resolve_mins=res))
        # Units: Towers A and B, 12 floors x 4 flats (SOR); Blocks C and D, 8 floors x 4 flats (MGA)
        units: dict[str, Unit] = {}
        for tower in "AB":
            for floor in range(1, 13):
                for n in range(1, 5):
                    u = Unit(property_id=sor.id, code=f"{tower}-{floor}{n:02d}", block=f"Tower {tower}", floor=floor, unit_type="3 BHK" if n in (1, 4) else "2 BHK")
                    units[u.code] = u
        mga_units = [Unit(property_id=mga.id, code=f"{b}-{f}{n:02d}", block=f"Block {b}", floor=f, unit_type="2 BHK") for b in "CD" for f in range(1, 9) for n in range(1, 5)]
        db.add_all(list(units.values()) + mga_units)
        db.add_all([CommonArea(property_id=sor.id, name=a) for a in SOR_AREAS] + [CommonArea(property_id=mga.id, name=a) for a in MGA_AREAS])
        await db.flush()
        # Residents and leases: each (resident, unit) pair in the sample log becomes a resident with an active lease.
        pairs: dict[str, str] = {}
        if SAMPLE.exists():
            for row in csv.DictReader(SAMPLE.open(encoding="utf-8-sig")):
                if row["resident"] and row["unit"]:
                    pairs.setdefault(row["resident"].strip(), row["unit"].strip())
        for i, (name, unit_code) in enumerate(sorted(pairs.items())):
            unit = units.get(unit_code)
            r = Resident(property_id=sor.id, full_name=name, phone=phone_for(name), email=email_for(name, "residents.example"),
                         resident_type="owner" if i % 3 == 0 else "tenant")
            db.add(r)
            await db.flush()
            if unit:
                db.add(Lease(reference=f"L-SOR-{1001 + i}", unit_id=unit.id, resident_id=r.id, start_date=date(2024 + i % 2, 1 + i % 12, 1),
                             status="active"))
        for i, name in enumerate(MGA_RESIDENTS):
            r = Resident(property_id=mga.id, full_name=name, phone=phone_for(name), email=email_for(name, "residents.example"))
            db.add(r)
            await db.flush()
            db.add(Lease(reference=f"L-MGA-{2001 + i}", unit_id=mga_units[i * 3].id, resident_id=r.id, start_date=date(2025, 1 + i % 12, 1), status="active"))
        # People
        cid = "lakeview"
        mgmt = depts["Management"]
        await _add_user(db, cid, "Rahul Bhat", "rahul.bhat@lakeview.example", roles["Regional Manager"], dept=mgmt, title="Regional Manager")
        await _add_user(db, cid, "Ananya Rao", "ananya.rao@lakeview.example", roles["Property Manager"], dept=mgmt, title="Property Manager", props=[sor])
        await _add_user(db, cid, "Vikram Hegde", "vikram.hegde@lakeview.example", roles["Property Manager"], dept=mgmt, title="Property Manager", props=[mga])
        await _add_user(db, cid, "Priya Sharma", "priya.sharma@lakeview.example", roles["Helpdesk Executive"], dept=depts["Helpdesk"], props=[sor, mga])
        await _add_user(db, cid, "Deepak Gowda", "deepak.gowda@lakeview.example", roles["Helpdesk Executive"], dept=depts["Helpdesk"], props=[sor])
        staff: dict[str, User] = {}
        props = {"SOR": sor, "MGA": mga}
        for name, title, dept, skills, ps in SOR_STAFF:
            staff[name] = await _add_user(db, cid, name, email_for(name, "lakeview.example"), roles["Field Staff"], dept=depts[dept], title=title,
                                          props=[props[p] for p in ps], skills=[cats[s] for s in skills])
        # The primary plumber is on leave, so new plumbing calls show the backup path.
        staff["Venkatesh B"].availability, staff["Venkatesh B"].availability_note = "on_leave", "Annual leave"
        for prop, rules in ((sor, SOR_RULES), (mga, MGA_RULES)):
            mgr = await db.scalar(select(User).where(User.email == ("ananya.rao@lakeview.example" if prop is sor else "vikram.hegde@lakeview.example")))
            for i, (cat, primary, backups) in enumerate(rules):
                db.add(AllocationRule(name=f"{prop.code} {cat}", property_id=prop.id, category_id=cats[cat].id, department_id=cats[cat].department_id,
                                      primary_user_id=staff[primary].id, backup_user_ids=[staff[b].id for b in backups], use_team_pool=True,
                                      manager_user_id=mgr.id, position=i))
        await db.commit()


async def seed_harbourline() -> None:
    today = date.today()
    await provision(NewCustomer(id="harbourline", name="Harbourline Property Management", short_name="HP", region="United Kingdom",
                                timezone="Europe/London", plan="Starter", valid_from=today - timedelta(days=30), valid_until=today + timedelta(days=330),
                                max_sites=4, max_users=15, modules=["helpdesk", "ai", "reports"], admin_email="olivia.price@harbourline.example",
                                admin_name="Olivia Price", admin_password=DEMO_PASSWORD))
    async with await tenant_session(_db("harbourline")) as db:
        fdy = Property(code="FDY", name="The Foundry", address="12 Jersey Street, Ancoats", city="Manchester")
        hbc = Property(code="HBC", name="Harbour Court", address="4 Mann Island", city="Liverpool")
        db.add_all([fdy, hbc])
        await db.flush()
        roles = {r.name: r for r in (await db.scalars(select(Role))).all()}
        # Roles renamed to Harbourline's own titles - same permissions, their language.
        roles["Field Staff"].name, roles["Field Staff"].description = "Maintenance Operative", "Attends and fixes reported issues."
        roles["Helpdesk Executive"].name = "Resident Services Advisor"
        depts = {d.name: d for d in (await db.scalars(select(Department))).all()}
        maint = await db.scalar(select(Category).where(Category.name == "Maintenance"))
        units = [Unit(property_id=p.id, code=f"{f}{c}", block="", floor=f) for p in (fdy, hbc) for f in range(1, 7) for c in "ABCD"]
        db.add_all(units)
        await db.flush()
        for i, name in enumerate(["Maya Patel", "Leon Brooks", "Sofia Almeida", "Noah Williams", "Amelia Chen", "Oliver Grant"]):
            r = Resident(property_id=(fdy if i % 2 == 0 else hbc).id, full_name=name, phone=f"+44 7700 900{400 + i}", email=email_for(name, "residents.example"))
            db.add(r)
            await db.flush()
            unit = next(u for u in units if u.property_id == r.property_id and u.code == f"{2 + i // 2}B")
            db.add(Lease(reference=f"L-HP-{3001 + i}", unit_id=unit.id, resident_id=r.id, start_date=date(2025, 3, 1), status="active"))
        cid = "harbourline"
        await _add_user(db, cid, "Hannah Reid", "hannah.reid@harbourline.example", roles["Property Manager"], dept=depts["Management"], props=[fdy, hbc])
        await _add_user(db, cid, "Ethan Clarke", "ethan.clarke@harbourline.example", roles["Helpdesk Executive"], dept=depts["Helpdesk"], props=[fdy, hbc])
        await _add_user(db, cid, "Dana Hughes", "dana.hughes@harbourline.example", roles["Field Staff"], dept=depts["Maintenance"],
                        props=[fdy], skills=[maint])
        await _add_user(db, cid, "Marcus Lee", "marcus.lee@harbourline.example", roles["Field Staff"], dept=depts["Maintenance"],
                        props=[fdy, hbc], skills=[maint])
        await db.commit()


async def seed_skyline() -> None:
    today = date.today()
    await provision(NewCustomer(id="skyline", name="Skyline Habitat Services", short_name="SH", region="Pune, India", timezone="Asia/Kolkata",
                                plan="Starter", valid_from=today - timedelta(days=377), valid_until=today - timedelta(days=12), max_sites=2,
                                max_users=10, modules=["helpdesk"], admin_email="neha.joshi@skyline.example", admin_name="Neha Joshi",
                                admin_password=DEMO_PASSWORD))


async def seed(reset: bool = False) -> None:
    await migrate.create_database(get_settings().registry_db)
    await migrate.upgrade_registry()
    if reset:
        await _reset()
    async with registry_session() as reg:
        if await reg.get(Customer, "lakeview"):
            print("Demo data already exists. Use --reset to recreate it.")
            return
    await seed_lakeview()
    await seed_harbourline()
    await seed_skyline()
    # Platform operations: platform administrator who also works with two customers.
    ops = await _account("kavya.rao@propdesk.example", "Kavya Rao", platform=True)
    for cid, db_name in (("lakeview", _db("lakeview")), ("harbourline", _db("harbourline"))):
        await _member(ops, cid)
        async with await tenant_session(db_name) as db:
            role = await db.scalar(select(Role).where(Role.name == "Regional Manager"))
            db.add(User(account_id=ops, email="kavya.rao@propdesk.example", full_name="Kavya Rao", role_id=role.id, title="Platform operations"))
            await db.commit()
    print("Demo organisations created. Import the sample ticket history with:\n"
          "  python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv --commit")
    print(f"All demo sign-ins use the password: {DEMO_PASSWORD}")
