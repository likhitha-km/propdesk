"""Automated daily and monthly reports (Excel + PDF) from stored CRM records.

Figures come from analytics.compute_metrics - the same function the dashboard uses.
The ticket register sheet keeps the column order of the legacy Excel ticket log.
"""
from __future__ import annotations

import io
import logging
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.deps import Ctx, audit, get_ctx, require_module
from app.core.errors import forbidden, invalid, not_found
from app.models import ACTIVE_STATUSES, Category, CommonArea, OrgSettings, Property, ReportRun, Resident, Ticket, Unit, User
from app.modules.analytics import compute_metrics, period_bounds
from app.modules.tickets.common import STATUS_LABEL

log = logging.getLogger("propdesk.reports")
router = APIRouter(prefix="/reports", tags=["reports"])

REGISTER_COLUMNS = ["Ticket number", "Logged at", "Channel", "Category", "Sub-category", "Subject", "Description", "Priority", "Severity",
                    "Status", "Unit", "Location / asset", "Resident", "Assigned to", "Response due", "First response", "Resolution due",
                    "Resolved", "Closed", "Response target missed", "Resolution target missed", "Escalation", "Minutes on hold", "Rating",
                    "Sentiment", "Property"]
ESCALATION_LABEL = {"none": "None", "waiting": "Escalated", "acknowledged": "Acknowledged", "exhausted": "Escalated to senior management"}


def _safe(v):
    """Prevents spreadsheet formula injection from free-text fields."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


async def register_rows(db: AsyncSession, cond, tz: str) -> list[list]:
    Cat, Sub, Asg = aliased(Category), aliased(Category), aliased(User)
    z = ZoneInfo(tz)

    def fmt(d):
        return d.astimezone(z).strftime("%d-%m-%Y %H:%M") if d else ""
    rows = (await db.execute(select(Ticket, Cat.name, Sub.name, Unit.code, CommonArea.name, Resident.full_name, Asg.full_name, Property.name)
                             .join(Property, Property.id == Ticket.property_id)
                             .outerjoin(Cat, Cat.id == Ticket.category_id).outerjoin(Sub, Sub.id == Ticket.subcategory_id)
                             .outerjoin(Unit, Unit.id == Ticket.unit_id).outerjoin(CommonArea, CommonArea.id == Ticket.common_area_id)
                             .outerjoin(Resident, Resident.id == Ticket.resident_id).outerjoin(Asg, Asg.id == Ticket.assignee_id)
                             .where(cond).order_by(Ticket.created_at, Ticket.number))).all()
    out = []
    for t, cat, sub, unit, area, res, asg, prop in rows:
        out.append([t.number, fmt(t.created_at), t.channel, cat or "", sub or "", t.subject, t.description, t.priority, t.severity or "",
                    STATUS_LABEL[t.status], unit or "", area or "", res or t.caller_name, asg or "", fmt(t.respond_due_at), fmt(t.first_response_at),
                    fmt(t.resolve_due_at), fmt(t.resolved_at), fmt(t.closed_at), "Yes" if t.respond_breached else "No",
                    "Yes" if t.resolve_breached else "No", ESCALATION_LABEL.get(t.escalation_state, t.escalation_state), t.hold_minutes,
                    t.rating or "", t.sentiment or "", prop])
    return out


# --- Excel ----------------------------------------------------------------------------
def build_xlsx(title: str, m: dict, logged: list[list], open_end: list[list]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")

    def sheet(ws, header: list[str], rows: list[list], widths: list[int] | None = None):
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill, c.alignment = head_font, head_fill, Alignment(vertical="center", wrap_text=True)
        for r in rows:
            ws.append([_safe(v) for v in r])
        ws.freeze_panes = "A2"
        for i, w in enumerate(widths or [18] * len(header), start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

    t = m["totals"]
    ws = wb.active
    ws.title = "Summary"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Period: {m['period']['start']} to {m['period']['end']} ({m['period']['timezone']})"])
    ws.append([])
    rows = [("Tickets logged", t["logged"]), ("Tickets resolved", t["resolved"]), ("Resolved on time", t["resolved_on_time"]),
            ("Resolved on time (%)", t["on_time_percent"]), ("Average hours to resolve (excl. on hold)", t["avg_hours_to_resolve"]),
            ("Median hours to resolve", t["median_hours_to_resolve"]), ("Average first response (minutes)", t["avg_first_response_mins"]),
            ("Responded on time (%)", t["response_on_time_percent"]), ("Open at end of period", t["open_at_end"]),
            ("Overdue at end of period", t["overdue_at_end"]), ("Response targets missed", t["response_breaches"]),
            ("Resolution targets missed", t["resolution_breaches"]), ("Escalated", t["escalated"]), ("Urgent tickets logged", t["urgent_logged"]),
            ("Negative sentiment (%)", t["negative_percent"]), ("Average resident rating", t["avg_rating"])]
    ws.append(["Measure", "Value"])
    for c in ws[4]:
        c.font, c.fill = head_font, head_fill
    for r in rows:
        ws.append([r[0], "" if r[1] is None else r[1]])
    ws.append([])
    ws.append(["Status of tickets logged", "Count"])
    for s, n in sorted(m["by_status"].items()):
        ws.append([STATUS_LABEL.get(s, s), n])
    ws.append([])
    ws.append(["Priority", "Count"])
    for p in ("Urgent", "High", "Normal", "Low"):
        ws.append([p, m["by_priority"].get(p, 0)])
    ws.append([])
    ws.append(["Sentiment", "Count"])
    for s in ("Positive", "Neutral", "Negative"):
        ws.append([s, m["sentiment"].get(s, 0)])
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 44, 16

    sheet(wb.create_sheet("By property"), ["Property", "Code", "Logged", "Resolved", "On time %", "Avg hours to resolve", "Open at end",
                                            "Overdue at end", "Negative", "Negative %"],
          [[p["name"], p["code"], p["logged"], p["resolved"], p["on_time_percent"], p["avg_hours_to_resolve"], p["open_at_end"],
            p["overdue_at_end"], p["negative"], p["negative_percent"]] for p in m["by_property"]], [32, 8, 10, 10, 10, 18, 12, 14, 10, 11])
    sheet(wb.create_sheet("By category"), ["Category", "Logged", "Resolved", "On time %", "Avg hours to resolve", "Open at end", "Negative"],
          [[c["name"], c["logged"], c["resolved"], c["on_time_percent"], c["avg_hours_to_resolve"], c["open_at_end"], c["negative"]]
           for c in m["by_category"]], [28, 10, 10, 10, 18, 12, 10])
    sheet(wb.create_sheet("Staff"), ["Staff member", "Resolved", "On time %", "Avg hours to resolve", "Open now"],
          [[s["name"], s["resolved"], s["on_time_percent"], s["avg_hours_to_resolve"], s["open_now"]] for s in m["staff"]], [28, 10, 10, 18, 10])
    sheet(wb.create_sheet("Daily trend" if m["trend"]["unit"] == "day" else "Monthly trend"), ["Date", "Logged", "Resolved"],
          [[p["date"], p["logged"], p["resolved"]] for p in m["trend"]["points"]], [14, 10, 10])
    widths = [13, 17, 12, 18, 22, 32, 50, 9, 9, 12, 9, 22, 20, 20, 17, 17, 17, 17, 17, 12, 12, 16, 10, 8, 10, 24]
    sheet(wb.create_sheet("Tickets logged"), REGISTER_COLUMNS, logged, widths)
    sheet(wb.create_sheet("Open at end of period"), REGISTER_COLUMNS, open_end, widths)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- PDF ------------------------------------------------------------------------------
def build_pdf(title: str, org: str, m: dict) -> bytes:
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    navy = colors.HexColor("#1F3A5F")
    styles = getSampleStyleSheet()
    P = lambda s, st="BodyText": Paragraph(escape(str(s)), styles[st])  # noqa: E731
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=title, author=org)
    t = m["totals"]

    def v(x, suffix=""):
        return "-" if x is None else f"{x}{suffix}"

    def table(header, rows, widths):
        tb = Table([header] + rows, colWidths=widths, repeatRows=1)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                                ("FONTSIZE", (0, 0), (-1, -1), 8), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F4F7")]),
                                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D0D5DD")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        return tb

    story = [P(org, "Heading4"), P(title, "Title"),
             P(f"Period {m['period']['start']} to {m['period']['end']} · generated {datetime.now(ZoneInfo(m['period']['timezone'])):%d %b %Y %H:%M}"),
             Spacer(1, 6 * mm)]
    kpis = [["Tickets logged", v(t["logged"]), "Resolved", v(t["resolved"])],
            ["Resolved on time", v(t["on_time_percent"], "%"), "Avg hours to resolve", v(t["avg_hours_to_resolve"])],
            ["Avg first response", v(t["avg_first_response_mins"], " min"), "Responded on time", v(t["response_on_time_percent"], "%")],
            ["Open at end", v(t["open_at_end"]), "Overdue at end", v(t["overdue_at_end"])],
            ["Escalated", v(t["escalated"]), "Negative sentiment", v(t["negative_percent"], "%")]]
    kt = Table(kpis, colWidths=[45 * mm, 40 * mm, 45 * mm, 40 * mm])
    kt.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
                            ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D0D5DD")),
                            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F4F7")), ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F2F4F7"))]))
    story += [kt, Spacer(1, 6 * mm)]

    pts = m["trend"]["points"]
    if pts and len(pts) > 1:
        d = Drawing(170 * mm, 55 * mm)
        ch = VerticalBarChart()
        ch.x, ch.y, ch.width, ch.height = 10 * mm, 8 * mm, 155 * mm, 42 * mm
        ch.data = [[p["logged"] for p in pts], [p["resolved"] for p in pts]]
        every = max(1, -(-len(pts) // 10))  # at most ~10 labels
        ch.categoryAxis.categoryNames = [(datetime.fromisoformat(p["date"]).strftime("%d %b") if m["trend"]["unit"] == "day" else p["date"][:7])
                                         if i % every == 0 else "" for i, p in enumerate(pts)]
        ch.categoryAxis.labels.fontSize, ch.valueAxis.labels.fontSize = 7, 7
        ch.bars[0].fillColor, ch.bars[1].fillColor = navy, colors.HexColor("#2E8B57")
        ch.valueAxis.valueMin = 0
        d.add(ch)
        story += [P("Tickets logged (dark) and resolved (green)", "Heading4"), d, Spacer(1, 4 * mm)]

    story += [P("By property", "Heading3"), table(["Property", "Logged", "Resolved", "On time", "Avg hrs", "Open", "Overdue", "Negative"],
              [[P(p["name"]), p["logged"], p["resolved"], v(p["on_time_percent"], "%"), v(p["avg_hours_to_resolve"]), p["open_at_end"],
                p["overdue_at_end"], p["negative"]] for p in m["by_property"]],
              [55 * mm, 16 * mm, 17 * mm, 17 * mm, 16 * mm, 14 * mm, 16 * mm, 17 * mm]), Spacer(1, 5 * mm)]
    story += [P("By category", "Heading3"), table(["Category", "Logged", "Resolved", "On time", "Avg hrs", "Open", "Negative"],
              [[P(c["name"]), c["logged"], c["resolved"], v(c["on_time_percent"], "%"), v(c["avg_hours_to_resolve"]), c["open_at_end"], c["negative"]]
               for c in m["by_category"]], [60 * mm, 18 * mm, 18 * mm, 18 * mm, 18 * mm, 16 * mm, 18 * mm]), Spacer(1, 5 * mm)]
    if m["top_issues"]:
        story += [P("Most reported issues", "Heading3"), table(["Issue", "Tickets"], [[P(i["name"]), i["count"]] for i in m["top_issues"]],
                                                              [140 * mm, 26 * mm]), Spacer(1, 5 * mm)]
    if m["staff"]:
        story += [P("Staff", "Heading3"), table(["Staff member", "Resolved", "On time", "Avg hrs", "Open now"],
                  [[P(s["name"]), s["resolved"], v(s["on_time_percent"], "%"), v(s["avg_hours_to_resolve"]), s["open_now"]] for s in m["staff"][:25]],
                  [70 * mm, 24 * mm, 24 * mm, 24 * mm, 24 * mm])]
    story += [Spacer(1, 6 * mm), P("Figures are calculated from PropDesk ticket records. Time to resolve excludes time on hold. "
                                   "The full ticket list is in the Excel version of this report.", "Italic")]
    doc.build(story)
    return buf.getvalue()


# --- Generation -------------------------------------------------------------------------
async def generate(db: AsyncSession, *, kind: str, start: date, end: date, property_ids: list[int] | None, tz: str, org_name: str,
                   generated_by: int | None) -> ReportRun:
    all_props = set((await db.scalars(select(Property.id))).all())
    scope = set(property_ids) if property_ids else all_props
    m = await compute_metrics(db, property_ids=scope, start=start, end=end, tz=tz)
    t0, t1 = period_bounds(tz, start, end)
    as_of = datetime.fromisoformat(m["period"]["as_of"])
    in_scope = Ticket.property_id.in_(scope or {-1})
    terminal_at = func.coalesce(Ticket.resolved_at, Ticket.closed_at, Ticket.cancelled_at, Ticket.created_at)
    logged = await register_rows(db, and_(in_scope, Ticket.created_at >= t0, Ticket.created_at < t1), tz)
    open_end = await register_rows(db, and_(in_scope, Ticket.created_at < as_of, or_(Ticket.status.in_(ACTIVE_STATUSES), terminal_at >= as_of)), tz)
    names = [p.name for p in (await db.scalars(select(Property).where(Property.id.in_(scope or {-1})).order_by(Property.name))).all()]
    where = "All properties" if not property_ids or set(property_ids) == all_props else ", ".join(names)
    label = {"daily": f"Daily operations report · {start:%d %b %Y}", "monthly": f"Monthly performance report · {start:%B %Y}",
             "custom": f"Operations report · {start:%d %b %Y} to {end:%d %b %Y}"}[kind]
    title = f"{label} · {where}"
    run = ReportRun(kind=kind, period_start=start, period_end=end, property_ids=sorted(property_ids) if property_ids else None, title=title[:200],
                    summary={"totals": m["totals"], "properties": len(scope)}, xlsx=build_xlsx(title, m, logged, open_end),
                    pdf=build_pdf(title, org_name, m), generated_by_id=generated_by)
    db.add(run)
    await db.flush()
    return run


async def scheduled_reports(db: AsyncSession, tz: str, now: datetime | None = None) -> list[str]:
    """Creates yesterday's daily report and last month's monthly report if they do not exist yet."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo(tz))
    settings = await db.get(OrgSettings, 1)
    org = settings.org_name if settings else ""
    made = []
    yesterday = local.date() - timedelta(days=1)
    last_month_end = local.date().replace(day=1) - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1)
    # One report for the whole organisation, plus one per property so property managers get their own.
    props = (await db.scalars(select(Property.id).where(Property.active.is_(True)).order_by(Property.id))).all()
    scopes: list[list[int] | None] = [None] + ([[p] for p in props] if len(props) > 1 else [])
    for kind, start, end in (("daily", yesterday, yesterday), ("monthly", last_month_start, last_month_end)):
        for scope in scopes:
            cond = ReportRun.property_ids.is_(None) if scope is None else ReportRun.property_ids == scope
            if not await db.scalar(select(ReportRun.id).where(ReportRun.kind == kind, ReportRun.period_start == start, ReportRun.generated_by_id.is_(None), cond)):
                await generate(db, kind=kind, start=start, end=end, property_ids=scope, tz=tz, org_name=org, generated_by=None)
                made.append(f"{kind} {start}{'' if scope is None else f' property {scope[0]}'}")
    await db.commit()
    return made


# --- API -------------------------------------------------------------------------------------
class GenerateIn(BaseModel):
    kind: str  # daily | monthly | custom
    day: date | None = None
    month: str | None = None  # YYYY-MM
    start: date | None = None
    end: date | None = None
    property_id: int | None = None


def _visible(ctx: Ctx, run: ReportRun, all_props: set[int]) -> bool:
    scope = set(run.property_ids) if run.property_ids else all_props
    return scope <= set(ctx.actor.property_ids)


@router.get("")
async def list_reports(kind: str = "", page: int = Query(1, ge=1), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.view")
    require_module(ctx, "reports")
    all_props = set((await ctx.db.scalars(select(Property.id))).all())
    q = select(ReportRun.id, ReportRun.kind, ReportRun.period_start, ReportRun.period_end, ReportRun.property_ids, ReportRun.title,
               ReportRun.summary, ReportRun.generated_at, ReportRun.generated_by_id, func.length(ReportRun.xlsx), func.length(ReportRun.pdf))
    if kind:
        q = q.where(ReportRun.kind == kind)
    rows = (await ctx.db.execute(q.order_by(ReportRun.generated_at.desc()).limit(400))).all()
    names = dict((await ctx.db.execute(select(User.id, User.full_name))).all())
    items = []
    for r in rows:
        scope = set(r.property_ids) if r.property_ids else all_props
        if not scope <= set(ctx.actor.property_ids):
            continue
        items.append({"id": r.id, "kind": r.kind, "period_start": r.period_start, "period_end": r.period_end, "title": r.title,
                      "totals": r.summary.get("totals", {}), "generated_at": r.generated_at,
                      "generated_by": names.get(r.generated_by_id) if r.generated_by_id else "Scheduled", "xlsx_bytes": r[9], "pdf_bytes": r[10]})
    return {"total": len(items), "items": items[(page - 1) * 25: page * 25]}


@router.post("/generate", status_code=201)
async def generate_now(body: GenerateIn, ctx: Ctx = Depends(get_ctx)):
    a = ctx.actor
    a.require("reports.view")
    require_module(ctx, "reports")
    tz = a.customer.timezone
    today = datetime.now(ZoneInfo(tz)).date()
    if body.kind == "daily":
        start = end = body.day or today - timedelta(days=1)
    elif body.kind == "monthly":
        try:
            y, mth = (int(x) for x in (body.month or "").split("-"))
            start = date(y, mth, 1)
        except ValueError:
            raise invalid("Choose a month.")
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    elif body.kind == "custom":
        if not body.start or not body.end or body.start > body.end or (body.end - body.start).days > 366:
            raise invalid("Choose a date range of up to one year.")
        start, end = body.start, body.end
    else:
        raise invalid("Choose daily, monthly or a custom range.")
    if start > today:
        raise invalid("Reports can only cover dates that have started.")
    if body.property_id:
        a.require_property(body.property_id)
        props = [body.property_id]
    else:
        props = None if a.scope_all else sorted(a.property_ids)
    settings = await ctx.db.get(OrgSettings, 1)
    run = await generate(ctx.db, kind=body.kind, start=start, end=end, property_ids=props, tz=tz, org_name=settings.org_name,
                         generated_by=a.user_id)
    await audit(ctx.db, a, "report.generate", "report", run.id, run.title)
    await ctx.db.commit()
    return {"id": run.id, "title": run.title}


@router.get("/{report_id}/download")
async def download(report_id: int, format: str = Query("xlsx", pattern="^(xlsx|pdf)$"), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.view")
    require_module(ctx, "reports")
    run = await ctx.db.get(ReportRun, report_id)
    all_props = set((await ctx.db.scalars(select(Property.id))).all())
    if not run or not _visible(ctx, run, all_props):
        raise not_found("Report")
    stem = f"propdesk-{run.kind}-{run.period_start:%Y%m%d}" + (f"-{run.period_end:%Y%m%d}" if run.period_end != run.period_start else "")
    if format == "pdf":
        return Response(run.pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{stem}.pdf"'})
    return Response(run.xlsx, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})
