"""One-time import of the legacy Excel ticket log.

Two steps: validate (nothing is written except the review report) and import.
Safe to run again: a ticket number that already exists is skipped, never duplicated.
The original file is never modified; an uploaded copy is kept only until the import completes.

Expected columns (as in Sample_Tickets.csv): ticket_number, created_at_ist, channel, category,
sub_category, subject, description, priority, severity, status, unit, location_asset, resident,
assigned_to, respond_due_ist, first_response_ist, resolve_due_ist, resolved_ist, closed_ist,
respond_breached, resolve_breached, escalation_state, hold_mins, rating, sentiment.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.deps import Ctx, audit, get_ctx, require_module
from app.core.errors import invalid, not_found
from app.models import (Category, CommonArea, ImportJob, ImportRow, Lease, Property, Resident, Ticket, TicketAssignment, Unit, User)
from app.modules import sla
from app.modules.tickets.common import add_event, bump_counter_past

router = APIRouter(prefix="/imports", tags=["history import"])

ALIASES = {
    "ticket_number": ["ticket_number", "ticket_no", "ticket_id", "ticket"],
    "created_at": ["created_at_ist", "created_at", "created", "logged_at", "date"],
    "channel": ["channel", "source"],
    "category": ["category"],
    "sub_category": ["sub_category", "subcategory", "sub-category"],
    "subject": ["subject", "title", "issue"],
    "description": ["description", "details", "call_notes", "notes"],
    "priority": ["priority"],
    "severity": ["severity"],
    "status": ["status"],
    "unit": ["unit", "flat", "unit_no"],
    "location_asset": ["location_asset", "location", "asset", "common_area"],
    "resident": ["resident", "tenant", "resident_name", "tenant_name"],
    "assigned_to": ["assigned_to", "assignee", "owner"],
    "respond_due": ["respond_due_ist", "respond_due", "response_due"],
    "first_response": ["first_response_ist", "first_response"],
    "resolve_due": ["resolve_due_ist", "resolve_due", "resolution_due"],
    "resolved": ["resolved_ist", "resolved", "resolved_at"],
    "closed": ["closed_ist", "closed", "closed_at"],
    "respond_breached": ["respond_breached", "response_breached"],
    "resolve_breached": ["resolve_breached", "resolution_breached"],
    "escalation_state": ["escalation_state", "escalation"],
    "hold_mins": ["hold_mins", "hold_minutes"],
    "rating": ["rating", "csat"],
    "sentiment": ["sentiment"],
    "property": ["property", "property_code", "site"],
}
REQUIRED = ["ticket_number", "created_at", "category", "status"]
STATUS_MAP = {"open": "assigned", "in progress": "in_progress", "on hold": "on_hold", "unassigned": "new", "new": "new", "assigned": "assigned",
              "resolved": "resolved", "closed": "closed", "cancelled": "cancelled", "canceled": "cancelled", "duplicate": "duplicate",
              "reopened": "reopened", "pending": "on_hold"}
PRIORITY_MAP = {"urgent": "Urgent", "critical": "Urgent", "high": "High", "normal": "Normal", "medium": "Normal", "low": "Low"}
CHANNEL_MAP = {"call": "Phone call", "inbound call": "Phone call", "phone": "Phone call", "phone call": "Phone call", "walk-in": "Walk-in",
               "walk in": "Walk-in", "email": "Email", "chat": "Chat", "portal": "Portal", "app": "Portal"}
ESCALATION_MAP = {"none": (0, "none"), "": (0, "none"), "waiting": (1, "waiting"), "acked": (1, "acknowledged"),
                  "acknowledged": (1, "acknowledged"), "exhausted": (2, "exhausted")}
DATE_FORMATS = ["%d-%m-%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"]
IMPORTED_OVERDUE = "Already overdue when imported from the ticket log"
TICKET_NO = re.compile(r"^[A-Za-z0-9]{2,10}-\d{1,8}$")


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _key(s) -> str:
    return _norm(s).lower()


def staff_key(name: str) -> str:
    """'Prakash H (Lift AMC)' -> 'prakash h'"""
    return _key(re.sub(r"\(.*?\)", "", name or ""))


def read_rows(filename: str, data: bytes) -> list[dict]:
    name = filename.lower()
    if name.endswith(".csv"):
        text = data.decode("utf-8-sig", errors="strict")
        rows = list(csv.DictReader(io.StringIO(text)))
        return [{(k or "").strip().lower().replace(" ", "_"): v for k, v in r.items()} for r in rows]
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [str(h or "").strip().lower().replace(" ", "_") for h in next(it, [])]
        out = [dict(zip(header, r)) for r in it if any(c not in (None, "") for c in r)]
        wb.close()
        return out
    raise invalid("Upload the ticket log as an Excel (.xlsx) or CSV file.")


def _pick(row: dict, field: str):
    for a in ALIASES[field]:
        if a in row and row[a] not in (None, ""):
            return row[a]
    return None


@dataclass
class RowResult:
    row_number: int
    ticket_number: str
    outcome: str = "ready"  # ready | warning | skip | error
    messages: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def warn(self, m):
        self.messages.append(m)
        if self.outcome == "ready":
            self.outcome = "warning"

    def fail(self, m):
        self.messages.append(m)
        self.outcome = "error"


class Resolver:
    """Looks up existing CRM records for the property once, then resolves each row against them."""

    def __init__(self, tz: str):
        self.tz = ZoneInfo(tz)

    async def load(self, db: AsyncSession, property_id: int) -> None:
        self.property_id = property_id
        cats = (await db.scalars(select(Category))).all()
        self.top = {_key(c.name): c for c in cats if c.parent_id is None}
        self.sub = {(c.parent_id, _key(c.name)): c for c in cats if c.parent_id is not None}
        self.units = {_key(u.code): u for u in (await db.scalars(select(Unit).where(Unit.property_id == property_id))).all()}
        self.areas = {_key(a.name): a for a in (await db.scalars(select(CommonArea).where(CommonArea.property_id == property_id))).all()}
        self.residents: dict[str, list[Resident]] = {}
        for r in (await db.scalars(select(Resident).where(Resident.property_id == property_id))).all():
            self.residents.setdefault(_key(r.full_name), []).append(r)
        self.leases = (await db.scalars(select(Lease).join(Unit, Unit.id == Lease.unit_id).where(Unit.property_id == property_id))).all()
        self.staff = {staff_key(u.full_name): u for u in (await db.scalars(select(User))).all()}
        self.existing = {n: imp for n, imp in (await db.execute(select(Ticket.number, Ticket.is_imported))).all()}
        recent = (await db.scalars(select(Ticket).where(Ticket.property_id == property_id)
                                   .order_by(Ticket.created_at.desc()).limit(5000))).all()
        self.recent: list[tuple[datetime, str, str, int | None]] = [
            (t.created_at, t.number, f"{t.unit_id or ''}|{t.common_area_id or ''}|{t.resident_id or ''}", t.subcategory_id) for t in recent]

    def date(self, v, label: str, r: RowResult, required=False) -> datetime | None:
        if v in (None, ""):
            if required:
                r.fail(f"{label} is missing")
            return None
        if isinstance(v, datetime):
            return (v if v.tzinfo else v.replace(tzinfo=self.tz)).astimezone(timezone.utc)
        s = _norm(v)
        for f in DATE_FORMATS:
            try:
                return datetime.strptime(s, f).replace(tzinfo=self.tz).astimezone(timezone.utc)
            except ValueError:
                continue
        (r.fail if required else r.warn)(f"{label} '{s}' is not a recognised date" + ("" if required else "; left blank"))
        return None


def validate_rows(rows: list[dict], res: Resolver) -> list[RowResult]:
    out: list[RowResult] = []
    seen: dict[str, int] = {}
    if rows:
        missing = [f for f in REQUIRED if not any(a in rows[0] for a in ALIASES[f])]
        if missing:
            raise invalid("The file is missing these columns: " + ", ".join(m.replace("_", " ") for m in missing) + ".")
    window = timedelta(hours=48)
    recent = list(res.recent)
    for i, row in enumerate(rows, start=2):  # row 1 is the header
        num = _norm(_pick(row, "ticket_number")).upper()
        r = RowResult(i, num)
        out.append(r)
        if not num:
            r.fail("Ticket number is missing")
            continue
        if not TICKET_NO.match(num):
            r.fail(f"Ticket number '{num}' is not in the expected format (for example SOR-00001)")
            continue
        if num in seen:
            r.fail(f"Ticket number repeats row {seen[num]}")
            continue
        seen[num] = i
        if num in res.existing:
            r.outcome = "skip"
            r.messages.append("Already imported" if res.existing[num] else "A ticket with this number already exists")
            continue
        d = r.data
        d["number"] = num
        d["created_at"] = res.date(_pick(row, "created_at"), "Logged date", r, required=True)
        cat_name = _norm(_pick(row, "category"))
        cat = res.top.get(_key(cat_name))
        if not cat:
            r.fail(f"Category '{cat_name}' is not set up in PropDesk" if cat_name else "Category is missing")
        else:
            d["category_id"] = cat.id
            sub_name = _norm(_pick(row, "sub_category"))
            sub = res.sub.get((cat.id, _key(sub_name))) if sub_name else None
            if sub_name and not sub:
                r.warn(f"Sub-category '{sub_name}' is not set up under {cat.name}; imported under the category only")
            d["subcategory_id"] = sub.id if sub else None
        status_raw = _key(_pick(row, "status"))
        status = STATUS_MAP.get(status_raw)
        if not status:
            r.fail(f"Status '{_pick(row, 'status')}' is not recognised")
        subject, desc = _norm(_pick(row, "subject")), _norm(_pick(row, "description"))
        if not subject and not desc:
            r.fail("Subject and description are both empty")
        d["subject"] = (subject or desc)[:200]
        d["description"] = desc or subject
        pr = _pick(row, "priority")
        d["priority"] = PRIORITY_MAP.get(_key(pr), None)
        if not d["priority"]:
            d["priority"] = "Normal"
            if pr:
                r.warn(f"Priority '{pr}' not recognised; set to Normal")
        sev = _norm(_pick(row, "severity")).title()
        d["severity"] = sev if sev in ("Low", "Medium", "High", "Critical") else None
        ch = _key(_pick(row, "channel"))
        d["channel"] = CHANNEL_MAP.get(ch, "Phone call")
        if ch and ch not in CHANNEL_MAP:
            r.warn(f"Channel '{_pick(row, 'channel')}' recorded as Phone call")
        legacy = {}
        unit_code = _norm(_pick(row, "unit"))
        unit = res.units.get(_key(unit_code)) if unit_code else None
        if unit_code and not unit:
            r.warn(f"Unit {unit_code} was not found at this property; the ticket is kept without a unit link")
            legacy["unit"] = unit_code
        d["unit_id"] = unit.id if unit else None
        area_name = _norm(_pick(row, "location_asset"))
        area = res.areas.get(_key(area_name)) if area_name else None
        if area_name and not area:
            r.warn(f"Common area '{area_name}' will be added to the property records")
            d["new_area"] = area_name
        d["common_area_id"] = area.id if area else None
        resident_name = _norm(_pick(row, "resident"))
        d["caller_name"] = resident_name
        if resident_name:
            matches = res.residents.get(_key(resident_name), [])
            lease = None
            if matches:
                pool = [x for x in res.leases if x.resident_id in {m.id for m in matches}]
                if unit:
                    pool = [x for x in pool if x.unit_id == unit.id] or pool
                if d.get("created_at"):
                    when = d["created_at"].date()
                    active = [x for x in pool if x.start_date <= when and (x.end_date is None or when <= x.end_date)]
                    pool = active or pool
                lease = pool[0] if pool else None
                resident = next((m for m in matches if lease and m.id == lease.resident_id), matches[0])
                d["resident_id"], d["lease_id"] = resident.id, lease.id if lease else None
                if not unit and lease:
                    d["unit_id"] = lease.unit_id
                if len(matches) > 1 and not lease:
                    r.warn(f"Several residents are called {resident_name}; linked to the first record")
            else:
                r.warn(f"Resident {resident_name} will be added to the property records")
                d["new_resident"] = resident_name
        if not d.get("unit_id") and not d.get("common_area_id") and not d.get("new_area"):
            if not unit_code and not area_name:
                r.warn("No unit or common area recorded")
        assignee = _norm(_pick(row, "assigned_to"))
        if assignee:
            u = res.staff.get(staff_key(assignee))
            if u:
                d["assignee_id"] = u.id
            else:
                r.warn(f"Staff member '{assignee}' is not set up in PropDesk; the ticket is imported without an assignee")
                legacy["assigned_to"] = assignee
        d["respond_due_at"] = res.date(_pick(row, "respond_due"), "Response due", r)
        d["first_response_at"] = res.date(_pick(row, "first_response"), "First response", r)
        d["resolve_due_at"] = res.date(_pick(row, "resolve_due"), "Resolution due", r)
        d["resolved_at"] = res.date(_pick(row, "resolved"), "Resolved date", r)
        d["closed_at"] = res.date(_pick(row, "closed"), "Closed date", r)
        c = d.get("created_at")
        if c:
            for k, label in (("first_response_at", "First response"), ("resolved_at", "Resolved date"), ("closed_at", "Closed date")):
                if d.get(k) and d[k] < c:
                    r.warn(f"{label} is before the logged date; left blank")
                    d[k] = None
        if status in ("resolved", "closed") and not d.get("resolved_at"):
            if d.get("closed_at"):
                d["resolved_at"] = d["closed_at"]
            else:
                r.warn("Resolved/closed ticket has no resolution date")
        if status == "closed" and not d.get("closed_at") and d.get("resolved_at"):
            d["closed_at"] = d["resolved_at"]
        d["status"] = "assigned" if status == "assigned" and d.get("assignee_id") else ("new" if status == "assigned" else status)
        d["respond_breached"] = _key(_pick(row, "respond_breached")) in ("yes", "y", "true", "1")
        d["resolve_breached"] = _key(_pick(row, "resolve_breached")) in ("yes", "y", "true", "1")
        esc = _key(_pick(row, "escalation_state"))
        if esc not in ESCALATION_MAP:
            r.warn(f"Escalation '{esc}' not recognised; recorded as none")
        d["escalation_level"], d["escalation_state"] = ESCALATION_MAP.get(esc, (0, "none"))
        try:
            d["hold_minutes"] = max(0, int(float(_pick(row, "hold_mins") or 0)))
        except ValueError:
            r.warn("Minutes on hold is not a number; set to 0")
            d["hold_minutes"] = 0
        rating = _pick(row, "rating")
        d["rating"] = None
        if rating not in (None, ""):
            try:
                rv = int(float(rating))
                if 1 <= rv <= 5:
                    d["rating"] = rv
                else:
                    r.warn(f"Rating {rating} is outside 1-5; left blank")
            except ValueError:
                r.warn(f"Rating '{rating}' is not a number; left blank")
        sent = _norm(_pick(row, "sentiment")).title()
        d["sentiment"] = sent if sent in ("Positive", "Neutral", "Negative") else None
        d["legacy"] = legacy or None
        # Possible duplicate: same place/person and same sub-category within 48 hours.
        if c and d["status"] != "duplicate" and r.outcome != "error":
            place = f"{d.get('unit_id') or ''}|{d.get('common_area_id') or d.get('new_area') or ''}|{d.get('resident_id') or d.get('new_resident') or ''}"
            for when, other, other_place, other_sub in recent:
                if other_place == place and other_sub == d.get("subcategory_id") and abs(when - c) <= window and place.strip("|"):
                    r.warn(f"Possibly the same issue as {other} (same place and type within 48 hours)")
                    break
            recent.append((c, num, place, d.get("subcategory_id")))
    return out


def summarise(results: list[RowResult]) -> dict:
    counts = {k: sum(1 for r in results if r.outcome == k) for k in ("ready", "warning", "skip", "error")}
    return {"total": len(results), **counts, "importable": counts["ready"] + counts["warning"]}


async def _job_file(ctx: Ctx, job: ImportJob) -> list[dict]:
    if not job.file_data:
        raise invalid("This import has already been completed. Upload the file again to check it.")
    return read_rows(job.file_name, job.file_data)


@router.post("/validate", status_code=201)
async def validate(property_id: int = Form(...), file: UploadFile = File(...), ctx: Ctx = Depends(get_ctx)):
    a = ctx.actor
    a.require("history.import")
    require_module(ctx, "migration")
    a.require_property(property_id)
    data = await file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
    if len(data) > get_settings().max_upload_mb * 1024 * 1024:
        raise invalid(f"The file is larger than {get_settings().max_upload_mb} MB.")
    name = (file.filename or "upload").replace("\\", "/").split("/")[-1][:200]
    rows = read_rows(name, data)
    if not rows:
        raise invalid("The file has no ticket rows.")
    if len(rows) > 20000:
        raise invalid("Import at most 20,000 tickets per file.")
    res = Resolver(a.customer.timezone)
    await res.load(ctx.db, property_id)
    results = validate_rows(rows, res)
    s = summarise(results)
    job = ImportJob(file_name=name, file_sha256=hashlib.sha256(data).hexdigest(), property_id=property_id, status="validated",
                    total_rows=s["total"], ready_rows=s["importable"], skipped_rows=s["skip"], failed_rows=s["error"],
                    warning_rows=s["warning"], file_data=data, created_by_id=a.user_id)
    ctx.db.add(job)
    await ctx.db.flush()
    ctx.db.add_all([ImportRow(job_id=job.id, row_number=r.row_number, ticket_number=r.ticket_number, outcome=r.outcome, messages=r.messages)
                    for r in results])
    previous = await ctx.db.scalar(select(func.count()).select_from(ImportJob).where(ImportJob.file_sha256 == job.file_sha256,
                                                                                     ImportJob.status == "imported"))
    await ctx.db.commit()
    return {"job_id": job.id, "file_name": name, "summary": s, "previously_imported": bool(previous),
            "rows": [{"row": r.row_number, "ticket_number": r.ticket_number, "outcome": r.outcome, "messages": r.messages} for r in results[:1000]]}


async def import_results(db: AsyncSession, property_id: int, results: list[RowResult], actor_id: int | None, file_name: str) -> dict:
    prop = await db.get(Property, property_id)
    created_areas: dict[str, int] = {}
    created_residents: dict[str, int] = {}
    imported = 0
    max_used = 0
    overdue_open: list[str] = []
    for r in results:
        if r.outcome not in ("ready", "warning"):
            continue
        d = dict(r.data)
        async with db.begin_nested():
            if d.get("new_area"):
                key = _key(d["new_area"])
                if key not in created_areas:
                    area = CommonArea(property_id=property_id, name=d["new_area"])
                    db.add(area)
                    await db.flush()
                    created_areas[key] = area.id
                d["common_area_id"] = created_areas[key]
            if d.get("new_resident"):
                key = _key(d["new_resident"])
                if key not in created_residents:
                    rs = Resident(property_id=property_id, full_name=d["new_resident"], notes="Added from imported ticket history")
                    db.add(rs)
                    await db.flush()
                    created_residents[key] = rs.id
                d["resident_id"] = created_residents[key]
            t = Ticket(number=d["number"], property_id=property_id, unit_id=d.get("unit_id"), common_area_id=d.get("common_area_id"),
                       resident_id=d.get("resident_id"), lease_id=d.get("lease_id"), caller_name=d.get("caller_name") or "Resident",
                       channel=d["channel"], subject=d["subject"], description=d["description"], category_id=d.get("category_id"),
                       subcategory_id=d.get("subcategory_id"), category_source="import", priority=d["priority"], priority_source="import",
                       severity=d.get("severity"), sentiment=d.get("sentiment"), analysis_status="skipped", status=d["status"],
                       assignee_id=d.get("assignee_id"), created_at=d["created_at"], assigned_at=d["created_at"] if d.get("assignee_id") else None,
                       first_response_at=d.get("first_response_at"), resolved_at=d.get("resolved_at") if d["status"] in ("resolved", "closed") else None,
                       closed_at=d.get("closed_at") if d["status"] == "closed" else None,
                       cancelled_at=(d.get("closed_at") or d.get("resolved_at") or d["created_at"]) if d["status"] in ("cancelled", "duplicate") else None,
                       respond_due_at=d.get("respond_due_at"), resolve_due_at=d.get("resolve_due_at"), respond_breached=d["respond_breached"],
                       resolve_breached=d["resolve_breached"], respond_breached_at=d.get("respond_due_at") if d["respond_breached"] else None,
                       resolve_breached_at=d.get("resolve_due_at") if d["resolve_breached"] else None, hold_minutes=d["hold_minutes"],
                       escalation_level=d["escalation_level"], escalation_state=d["escalation_state"],
                       escalated_at=d["created_at"] if d["escalation_level"] else None,
                       escalation_reason="Escalated before migration" if d["escalation_level"] else "",
                       rating=d.get("rating"), is_imported=True, legacy=d.get("legacy"), created_by_id=None)
            now = datetime.now(timezone.utc)
            if t.status == "on_hold":
                t.hold_started_at, t.hold_reason = now, "On hold before migration"
            if t.status in ("new", "assigned", "in_progress", "on_hold", "reopened"):
                # Already late in the old log: record it now so the monitor does not send one alert per ticket.
                if not t.first_response_at and t.respond_due_at and t.respond_due_at < now and not t.respond_breached:
                    t.respond_breached, t.respond_breached_at = True, t.respond_due_at
                if t.resolve_due_at and t.resolve_due_at < now and not t.resolve_breached:
                    t.resolve_breached, t.resolve_breached_at = True, t.resolve_due_at
                if t.escalation_level == 0 and (t.resolve_breached or t.respond_breached):
                    t.escalation_level, t.escalation_state, t.escalated_at, t.escalation_reason = 1, "waiting", now, IMPORTED_OVERDUE
                if t.resolve_breached or t.respond_breached:
                    overdue_open.append(t.number)
            db.add(t)
            await db.flush()
            if not t.resolve_due_at:
                await sla.apply_targets(db, t)
            if t.assignee_id:
                db.add(TicketAssignment(ticket_id=t.id, user_id=t.assignee_id, reason="import", explanation="Assignment from ticket history",
                                        assigned_at=t.created_at, released_at=None if t.status in ("assigned", "in_progress", "on_hold", "reopened") else (t.resolved_at or t.closed_at)))
            add_event(db, t, "imported", "system", f"Imported from ticket history ({file_name}, row {r.row_number})", actor_id=actor_id,
                      detail={"warnings": r.messages} if r.messages else None)
            r.data["ticket_id"] = t.id
            imported += 1
            max_used = max(max_used, int(d["number"].split("-")[-1]) if d["number"].upper().startswith(prop.code.upper() + "-") else 0)
    if max_used:
        await bump_counter_past(db, property_id, max_used)
    if overdue_open:
        from app.modules.notifications import managers_for, notify
        await notify(db, await managers_for(db, property_id), "escalated", f"{len(overdue_open)} imported open tickets were already overdue",
                     f"They are marked as escalated at {prop.name}: {', '.join(overdue_open[:12])}{'…' if len(overdue_open) > 12 else ''}",
                     severity="critical", dedupe=f"import_overdue:{property_id}:{datetime.now(timezone.utc):%Y%m%d%H%M}")
    return {"imported": imported, "new_common_areas": len(created_areas), "new_residents": len(created_residents), "already_overdue": len(overdue_open)}


@router.post("/{job_id}/commit")
async def commit(job_id: int, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):
    from app.modules.ai import service as ai
    a = ctx.actor
    a.require("history.import")
    require_module(ctx, "migration")
    job = await ctx.db.get(ImportJob, job_id, with_for_update=True)
    if not job or not a.can_access_property(job.property_id):
        raise not_found("Import")
    rows = await _job_file(ctx, job)
    res = Resolver(a.customer.timezone)
    await res.load(ctx.db, job.property_id)
    results = validate_rows(rows, res)  # re-check against the current records
    outcome = await import_results(ctx.db, job.property_id, results, a.user_id, job.file_name)
    s = summarise(results)
    job.status, job.imported_rows, job.skipped_rows, job.failed_rows, job.warning_rows = "imported", outcome["imported"], s["skip"], s["error"], s["warning"]
    job.completed_at, job.file_data = datetime.now(timezone.utc), None
    await ctx.db.execute(ImportRow.__table__.delete().where(ImportRow.job_id == job.id))
    ctx.db.add_all([ImportRow(job_id=job.id, row_number=r.row_number, ticket_number=r.ticket_number,
                              outcome="imported" if r.data.get("ticket_id") else r.outcome, messages=r.messages, ticket_id=r.data.get("ticket_id"))
                    for r in results])
    await audit(ctx.db, a, "history.import", "import_job", job.id, f"Imported {outcome['imported']} tickets from {job.file_name}", None,
                {**outcome, **s})
    trained = await ai.train_org_model(ctx.db)
    await ctx.db.commit()
    background.add_task(ai.analyse_imported, a.customer.database_name, a.customer.id)
    return {"job_id": job.id, **outcome, "skipped": s["skip"], "failed": s["error"], "with_warnings": s["warning"],
            "learned_from_history": {"samples": trained.samples, "accuracy": trained.accuracy} if trained else None}


@router.get("")
async def list_jobs(ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("history.import")
    jobs = (await ctx.db.scalars(select(ImportJob).where(ImportJob.property_id.in_(ctx.actor.property_ids or {-1}))
                                 .order_by(ImportJob.created_at.desc()).limit(50))).all()
    return [{"id": j.id, "file_name": j.file_name, "property_id": j.property_id, "status": j.status, "total": j.total_rows,
             "importable": j.ready_rows, "imported": j.imported_rows, "skipped": j.skipped_rows, "failed": j.failed_rows,
             "warnings": j.warning_rows, "created_at": j.created_at, "completed_at": j.completed_at} for j in jobs]


@router.get("/{job_id}")
async def job_rows(job_id: int, outcome: str = "", page: int = Query(1, ge=1), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("history.import")
    job = await ctx.db.get(ImportJob, job_id)
    if not job or not ctx.actor.can_access_property(job.property_id):
        raise not_found("Import")
    q = select(ImportRow).where(ImportRow.job_id == job.id)
    if outcome:
        q = q.where(ImportRow.outcome == outcome)
    rows = (await ctx.db.scalars(q.order_by(ImportRow.row_number).offset((page - 1) * 200).limit(200))).all()
    return {"id": job.id, "file_name": job.file_name, "status": job.status,
            "rows": [{"row": r.row_number, "ticket_number": r.ticket_number, "outcome": r.outcome, "messages": r.messages} for r in rows]}
