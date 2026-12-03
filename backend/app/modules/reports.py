"""Automated daily and monthly reports (Excel + PDF) from stored CRM records.

Figures come from analytics.compute_metrics - the same function the dashboard uses.
The ticket list sheets keep the column order of the legacy Excel ticket log.

What a report contains (sections, ticket-list columns, Excel and/or PDF, category and
priority filters) is configurable - see report_contents.py:
  * reports.view       - see and download reports, create one with a saved layout
  * reports.customise  - choose the contents of the reports they create
  * reports.configure  - manage saved layouts and the automatic daily / monthly reports
"""
from __future__ import annotations

import io
import logging
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.deps import Ctx, audit, get_ctx, require_module
from app.core.errors import AppError, conflict, invalid, not_found
from app.models import ACTIVE_STATUSES, Category, CommonArea, OrgSettings, Property, ReportLayout, ReportRun, Resident, Ticket, Unit, User
from app.modules import report_contents as rc
from app.modules.analytics import compute_metrics, period_bounds
from app.modules.tickets.common import STATUS_LABEL

log = logging.getLogger("propdesk.reports")
router = APIRouter(prefix="/reports", tags=["reports"])

REGISTER_COLUMNS = [label for _, label in rc.COLUMNS]  # the full legacy column set
ESCALATION_LABEL = {"none": "None", "waiting": "Escalated", "acknowledged": "Acknowledged", "exhausted": "Escalated to senior management"}
COLUMN_WIDTH = {"number": 13, "logged_at": 17, "channel": 12, "category": 18, "subcategory": 22, "subject": 32, "description": 50,
                "priority": 9, "severity": 9, "status": 12, "unit": 9, "location": 22, "resident": 20, "assignee": 20, "response_due": 17,
                "first_response": 17, "resolution_due": 17, "resolved": 17, "closed": 17, "response_missed": 12, "resolution_missed": 12,
                "escalation": 16, "hold_minutes": 10, "rating": 8, "sentiment": 10, "property": 24}


def _safe(v):
    """Prevents spreadsheet formula injection from free-text fields."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


async def register_rows(db: AsyncSession, cond, tz: str, columns: list[str] | None = None) -> list[list]:
    """Ticket list rows with the chosen columns, in the legacy column order."""
    columns = columns or rc.COLUMN_KEYS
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
        v = {"number": t.number, "logged_at": fmt(t.created_at), "channel": t.channel, "category": cat or "", "subcategory": sub or "",
             "subject": t.subject, "description": t.description, "priority": t.priority, "severity": t.severity or "",
             "status": STATUS_LABEL[t.status], "unit": unit or "", "location": area or "", "resident": res or t.caller_name,
             "assignee": asg or "", "response_due": fmt(t.respond_due_at), "first_response": fmt(t.first_response_at),
             "resolution_due": fmt(t.resolve_due_at), "resolved": fmt(t.resolved_at), "closed": fmt(t.closed_at),
             "response_missed": "Yes" if t.respond_breached else "No", "resolution_missed": "Yes" if t.resolve_breached else "No",
             "escalation": ESCALATION_LABEL.get(t.escalation_state, t.escalation_state), "hold_minutes": t.hold_minutes,
             "rating": t.rating or "", "sentiment": t.sentiment or "", "property": prop}
        out.append([v[c] for c in columns])
    return out


# --- Excel ----------------------------------------------------------------------------
def build_xlsx(title: str, m: dict, logged: list[list], open_end: list[list], contents: dict | None = None, filters: str = "") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    contents = contents or rc.STANDARD
    on = set(contents["sections"])
    columns = contents["columns"]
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

    def heading(ws, label: str):
        ws.append([label, "Value" if label == "Measure" else "Count"])
        for c in ws[ws.max_row]:
            c.font, c.fill = head_font, head_fill

    t = m["totals"]
    ws = wb.active
    ws.title = "Summary" if on & {"summary", "counts"} else "About this report"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Period: {m['period']['start']} to {m['period']['end']} ({m['period']['timezone']})"])
    if filters:
        ws.append([f"Only tickets matching: {filters}"])
    ws.append([])
    if "summary" in on:
        heading(ws, "Measure")
        for label, val in [("Tickets logged", t["logged"]), ("Tickets resolved", t["resolved"]), ("Resolved on time", t["resolved_on_time"]),
                           ("Resolved on time (%)", t["on_time_percent"]), ("Average hours to resolve (excl. on hold)", t["avg_hours_to_resolve"]),
                           ("Median hours to resolve", t["median_hours_to_resolve"]), ("Average first response (minutes)", t["avg_first_response_mins"]),
                           ("Responded on time (%)", t["response_on_time_percent"]), ("Open at end of period", t["open_at_end"]),
                           ("Overdue at end of period", t["overdue_at_end"]), ("Response targets missed", t["response_breaches"]),
                           ("Resolution targets missed", t["resolution_breaches"]), ("Escalated", t["escalated"]),
                           ("Urgent tickets logged", t["urgent_logged"]), ("Negative sentiment (%)", t["negative_percent"]),
                           ("Average resident rating", t["avg_rating"])]:
            ws.append([label, "" if val is None else val])
        ws.append([])
    if "counts" in on:
        heading(ws, "Status of tickets logged")
        for s, n in sorted(m["by_status"].items()):
            ws.append([STATUS_LABEL.get(s, s), n])
        ws.append([])
        heading(ws, "Priority")
        for p in ("Urgent", "High", "Normal", "Low"):
            ws.append([p, m["by_priority"].get(p, 0)])
        ws.append([])
        heading(ws, "Sentiment")
        for s in ("Positive", "Neutral", "Negative"):
            ws.append([s, m["sentiment"].get(s, 0)])
    if not on & {"summary", "counts"}:
        ws.append(["Included in this report:"])
        for k, label, *_ in rc.SECTIONS:
            if k in on:
                ws.append([f"  {label}"])
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 44, 16

    if "by_property" in on:
        sheet(wb.create_sheet("By property"), ["Property", "Code", "Logged", "Resolved", "On time %", "Avg hours to resolve", "Open at end",
                                                "Overdue at end", "Negative", "Negative %"],
              [[p["name"], p["code"], p["logged"], p["resolved"], p["on_time_percent"], p["avg_hours_to_resolve"], p["open_at_end"],
                p["overdue_at_end"], p["negative"], p["negative_percent"]] for p in m["by_property"]], [32, 8, 10, 10, 10, 18, 12, 14, 10, 11])
    if "by_category" in on:
        sheet(wb.create_sheet("By category"), ["Category", "Logged", "Resolved", "On time %", "Avg hours to resolve", "Open at end", "Negative"],
              [[c["name"], c["logged"], c["resolved"], c["on_time_percent"], c["avg_hours_to_resolve"], c["open_at_end"], c["negative"]]
               for c in m["by_category"]], [28, 10, 10, 10, 18, 12, 10])
    if "top_issues" in on:
        sheet(wb.create_sheet("Most reported issues"), ["Issue", "Tickets"], [[i["name"], i["count"]] for i in m["top_issues"]], [48, 10])
    if "staff" in on:
        sheet(wb.create_sheet("Staff"), ["Staff member", "Assigned (logged in period)", "Resolved", "On time %", "Avg hours to resolve",
                                         "Open now", "Negative sentiment", "Negative %"],
              [[s["name"], s["assigned"], s["resolved"], s["on_time_percent"], s["avg_hours_to_resolve"], s["open_now"], s["negative"],
                s["negative_percent"]] for s in m["staff"]], [28, 14, 10, 10, 18, 10, 12, 11])
    if "trend" in on:
        sheet(wb.create_sheet("Daily trend" if m["trend"]["unit"] == "day" else "Monthly trend"), ["Date", "Logged", "Resolved", "Negative sentiment", "Negative %"],
              [[p["date"], p["logged"], p["resolved"], p["negative"], p["negative_percent"]] for p in m["trend"]["points"]], [14, 10, 10, 12, 11])
    header = [rc.COLUMN_LABEL[c] for c in columns]
    widths = [COLUMN_WIDTH.get(c, 16) for c in columns]
    if "tickets_logged" in on:
        sheet(wb.create_sheet("Tickets logged"), header, logged, widths)
    if "open_at_end" in on:
        sheet(wb.create_sheet("Open at end of period"), header, open_end, widths)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- PDF ------------------------------------------------------------------------------
def build_pdf(title: str, org: str, m: dict, contents: dict | None = None, filters: str = "") -> bytes:
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    contents = contents or rc.STANDARD
    on = set(contents["sections"])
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
             P(f"Period {m['period']['start']} to {m['period']['end']} · generated {datetime.now(ZoneInfo(m['period']['timezone'])):%d %b %Y %H:%M}")]
    if filters:
        story.append(P(f"Only tickets matching: {filters}"))
    story.append(Spacer(1, 6 * mm))
    if "summary" in on:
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
    if "trend" in on and pts and len(pts) > 1:
        d = Drawing(170 * mm, 55 * mm)
        ch = VerticalBarChart()
        ch.x, ch.y, ch.width, ch.height = 10 * mm, 8 * mm, 155 * mm, 42 * mm
        ch.data = [[p["logged"] for p in pts], [p["resolved"] for p in pts], [p["negative"] for p in pts]]
        every = max(1, -(-len(pts) // 10))  # at most ~10 labels
        ch.categoryAxis.categoryNames = [(datetime.fromisoformat(p["date"]).strftime("%d %b") if m["trend"]["unit"] == "day" else p["date"][:7])
                                         if i % every == 0 else "" for i, p in enumerate(pts)]
        ch.categoryAxis.labels.fontSize, ch.valueAxis.labels.fontSize = 7, 7
        ch.bars[0].fillColor, ch.bars[1].fillColor, ch.bars[2].fillColor = navy, colors.HexColor("#2E8B57"), colors.HexColor("#C0392B")
        ch.valueAxis.valueMin = 0
        d.add(ch)
        story += [P("Tickets logged (dark), resolved (green) and logged with negative sentiment (red)", "Heading4"), d, Spacer(1, 4 * mm)]

    if "counts" in on:
        status_rows = [[STATUS_LABEL.get(s, s), n] for s, n in sorted(m["by_status"].items())] or [["No tickets", 0]]
        prio_rows = [[p, m["by_priority"].get(p, 0)] for p in ("Urgent", "High", "Normal", "Low")]
        sent_rows = [[s, m["sentiment"].get(s, 0)] for s in ("Positive", "Neutral", "Negative")]
        grid = Table([[table(["Status", "Tickets"], status_rows, [32 * mm, 18 * mm]), table(["Priority", "Tickets"], prio_rows, [28 * mm, 18 * mm]),
                       table(["Sentiment", "Tickets"], sent_rows, [28 * mm, 18 * mm])]], colWidths=[56 * mm, 52 * mm, 52 * mm])
        grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story += [P("Tickets logged by status, priority and sentiment", "Heading3"), grid, Spacer(1, 5 * mm)]
    if "by_property" in on:
        story += [P("By property", "Heading3"), table(["Property", "Logged", "Resolved", "On time", "Avg hrs", "Open", "Overdue", "Negative"],
                  [[P(p["name"]), p["logged"], p["resolved"], v(p["on_time_percent"], "%"), v(p["avg_hours_to_resolve"]), p["open_at_end"],
                    p["overdue_at_end"], p["negative"]] for p in m["by_property"]],
                  [55 * mm, 16 * mm, 17 * mm, 17 * mm, 16 * mm, 14 * mm, 16 * mm, 17 * mm]), Spacer(1, 5 * mm)]
    if "by_category" in on:
        story += [P("By category", "Heading3"), table(["Category", "Logged", "Resolved", "On time", "Avg hrs", "Open", "Negative"],
                  [[P(c["name"]), c["logged"], c["resolved"], v(c["on_time_percent"], "%"), v(c["avg_hours_to_resolve"]), c["open_at_end"], c["negative"]]
                   for c in m["by_category"]], [60 * mm, 18 * mm, 18 * mm, 18 * mm, 18 * mm, 16 * mm, 18 * mm]), Spacer(1, 5 * mm)]
    if "top_issues" in on and m["top_issues"]:
        story += [P("Most reported issues", "Heading3"), table(["Issue", "Tickets"], [[P(i["name"]), i["count"]] for i in m["top_issues"]],
                                                              [140 * mm, 26 * mm]), Spacer(1, 5 * mm)]
    if "staff" in on and m["staff"]:
        story += [P("Staff", "Heading3"), table(["Staff member", "Assigned", "Resolved", "On time", "Avg hrs", "Open now", "Negative"],
                  [[P(s["name"]), s["assigned"], s["resolved"], v(s["on_time_percent"], "%"), v(s["avg_hours_to_resolve"]), s["open_now"],
                    v(s["negative_percent"], "%")] for s in m["staff"][:25]],
                  [52 * mm, 19 * mm, 19 * mm, 19 * mm, 19 * mm, 19 * mm, 19 * mm])]
    note = "Figures are calculated from PropDesk ticket records. Time to resolve excludes time on hold."
    if on & rc.LIST_SECTIONS and "xlsx" in contents["formats"]:
        note += " The full ticket list is in the Excel version of this report."
    story += [Spacer(1, 6 * mm), P(note, "Italic")]
    doc.build(story)
    return buf.getvalue()


# --- Generation -------------------------------------------------------------------------
async def generate(db: AsyncSession, *, kind: str, start: date, end: date, property_ids: list[int] | None, tz: str, org_name: str,
                   generated_by: int | None, contents: dict | None = None, layout_name: str | None = None) -> ReportRun:
    contents = contents or dict(rc.STANDARD)
    all_props = set((await db.scalars(select(Property.id))).all())
    scope = set(property_ids) if property_ids else all_props
    cats, prios = contents.get("category_ids") or None, contents.get("priorities") or None
    m = await compute_metrics(db, property_ids=scope, start=start, end=end, tz=tz, category_ids=cats, priorities=prios)
    t0, t1 = period_bounds(tz, start, end)
    as_of = datetime.fromisoformat(m["period"]["as_of"])
    filt = [Ticket.property_id.in_(scope or {-1})]
    if cats:
        filt.append(or_(Ticket.category_id.in_(cats), Ticket.subcategory_id.in_(cats)))
    if prios:
        filt.append(Ticket.priority.in_(prios))
    on = set(contents["sections"])
    want_xlsx = "xlsx" in contents["formats"]
    terminal_at = func.coalesce(Ticket.resolved_at, Ticket.closed_at, Ticket.cancelled_at, Ticket.created_at)
    logged = await register_rows(db, and_(*filt, Ticket.created_at >= t0, Ticket.created_at < t1), tz, contents["columns"]) \
        if want_xlsx and "tickets_logged" in on else []
    open_end = await register_rows(db, and_(*filt, Ticket.created_at < as_of, or_(Ticket.status.in_(ACTIVE_STATUSES), terminal_at >= as_of)),
                                   tz, contents["columns"]) if want_xlsx and "open_at_end" in on else []
    names = [p.name for p in (await db.scalars(select(Property).where(Property.id.in_(scope or {-1})).order_by(Property.name))).all()]
    where = "All properties" if not property_ids or set(property_ids) == all_props else ", ".join(names)
    label = {"daily": f"Daily operations report · {start:%d %b %Y}", "monthly": f"Monthly performance report · {start:%B %Y}",
             "custom": f"Operations report · {start:%d %b %Y} to {end:%d %b %Y}"}[kind]
    title = f"{label} · {where}"
    filters = await rc.filters_text(db, contents)
    run = ReportRun(kind=kind, period_start=start, period_end=end, property_ids=sorted(property_ids) if property_ids else None, title=title[:200],
                    summary={"totals": m["totals"], "properties": len(scope), "filters": filters},
                    xlsx=build_xlsx(title, m, logged, open_end, contents, filters) if want_xlsx else None,
                    pdf=build_pdf(title, org_name, m, contents, filters) if "pdf" in contents["formats"] else None,
                    contents=contents, layout_name=layout_name or (rc.STANDARD_NAME if rc.is_standard(contents) else None),
                    generated_by_id=generated_by)
    db.add(run)
    await db.flush()
    return run


async def scheduled_contents(db: AsyncSession, settings: OrgSettings | None) -> tuple[dict, str]:
    """The contents the automatic reports use: the chosen layout, or the standard contents."""
    if settings and settings.report_layout_id:
        layout = await db.get(ReportLayout, settings.report_layout_id)
        if layout:
            try:
                return await rc.normalise(db, layout.contents), layout.name
            except AppError:  # e.g. a category in the layout was removed; fall back rather than skip the report
                log.warning("Report layout %s is no longer valid; using the standard contents", layout.id)
    return dict(rc.STANDARD), rc.STANDARD_NAME


async def scheduled_reports(db: AsyncSession, tz: str, now: datetime | None = None) -> list[str]:
    """Creates yesterday's daily report and last month's monthly report if they do not exist yet."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo(tz))
    settings = await db.get(OrgSettings, 1)
    org = settings.org_name if settings else ""
    contents, layout_name = await scheduled_contents(db, settings)
    made = []
    yesterday = local.date() - timedelta(days=1)
    last_month_end = local.date().replace(day=1) - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1)
    # One report for the whole organisation, plus (if switched on) one per property so property managers get their own.
    props = (await db.scalars(select(Property.id).where(Property.active.is_(True)).order_by(Property.id))).all()
    per_property = settings.report_per_property if settings else True
    scopes: list[list[int] | None] = [None] + ([[p] for p in props] if len(props) > 1 and per_property else [])
    kinds = [(k, s, e) for k, s, e, enabled in (("daily", yesterday, yesterday, settings.report_daily if settings else True),
                                                  ("monthly", last_month_start, last_month_end, settings.report_monthly if settings else True))
             if enabled]
    for kind, start, end in kinds:
        for scope in scopes:
            cond = ReportRun.property_ids.is_(None) if scope is None else ReportRun.property_ids == scope
            if not await db.scalar(select(ReportRun.id).where(ReportRun.kind == kind, ReportRun.period_start == start, ReportRun.generated_by_id.is_(None), cond)):
                await generate(db, kind=kind, start=start, end=end, property_ids=scope, tz=tz, org_name=org, generated_by=None,
                               contents=contents, layout_name=layout_name)
                made.append(f"{kind} {start}{'' if scope is None else f' property {scope[0]}'}")
    await db.commit()
    return made


# --- API: report contents, layouts and automatic reports ---------------------------------
class ContentsIn(BaseModel):
    sections: list[str] = Field(default_factory=list, max_length=20)
    columns: list[str] = Field(default_factory=list, max_length=40)
    formats: list[str] = Field(default_factory=list, max_length=2)
    category_ids: list[int] = Field(default_factory=list, max_length=100)
    priorities: list[str] = Field(default_factory=list, max_length=4)


class LayoutIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    contents: ContentsIn


class ScheduleIn(BaseModel):
    daily: bool = True
    monthly: bool = True
    per_property: bool = True
    layout_id: int | None = None


def _layout(x: ReportLayout) -> dict:
    return {"id": x.id, "name": x.name, "description": x.description, "contents": x.contents, "updated_at": x.updated_at}


@router.get("/setup")
async def report_setup(ctx: Ctx = Depends(get_ctx)):
    """Everything the report screens need: the catalogue of options, saved layouts and the automatic-report settings."""
    a = ctx.actor
    a.require("reports.view")
    require_module(ctx, "reports")
    s = await ctx.db.get(OrgSettings, 1)
    layouts = (await ctx.db.scalars(select(ReportLayout).order_by(ReportLayout.name))).all()
    return {**rc.catalogue(), "layouts": [_layout(x) for x in layouts],
            "schedule": {"daily": s.report_daily, "monthly": s.report_monthly, "per_property": s.report_per_property, "layout_id": s.report_layout_id},
            "can_customise": a.can("reports.customise"), "can_configure": a.can("reports.configure")}


@router.post("/layouts", status_code=201)
async def create_layout(body: LayoutIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.configure")
    require_module(ctx, "reports")
    name = body.name.strip()
    if name.lower() == rc.STANDARD_NAME.lower() or await ctx.db.scalar(select(ReportLayout.id).where(func.lower(ReportLayout.name) == name.lower())):
        raise conflict("A layout with this name already exists.", "DUPLICATE_LAYOUT")
    x = ReportLayout(name=name, description=body.description.strip(), contents=await rc.normalise(ctx.db, body.contents.model_dump()),
                     created_by_id=ctx.actor.user_id)
    ctx.db.add(x)
    await ctx.db.flush()
    await audit(ctx.db, ctx.actor, "report_layout.create", "report_layout", x.id, f"Report layout '{x.name}' created", after=x.contents)
    await ctx.db.commit()
    return _layout(x)


@router.put("/layouts/{layout_id}")
async def update_layout(layout_id: int, body: LayoutIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.configure")
    require_module(ctx, "reports")
    x = await ctx.db.get(ReportLayout, layout_id)
    if not x:
        raise not_found("Report layout")
    name = body.name.strip()
    if name.lower() == rc.STANDARD_NAME.lower() or await ctx.db.scalar(select(ReportLayout.id).where(
            func.lower(ReportLayout.name) == name.lower(), ReportLayout.id != layout_id)):
        raise conflict("A layout with this name already exists.", "DUPLICATE_LAYOUT")
    before = x.contents
    x.name, x.description, x.contents = name, body.description.strip(), await rc.normalise(ctx.db, body.contents.model_dump())
    await audit(ctx.db, ctx.actor, "report_layout.update", "report_layout", x.id, f"Report layout '{x.name}' changed", before=before, after=x.contents)
    await ctx.db.commit()
    await ctx.db.refresh(x)  # updated_at is set by the database on UPDATE; load it here rather than lazily
    return _layout(x)


@router.delete("/layouts/{layout_id}", status_code=204)
async def delete_layout(layout_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.configure")
    require_module(ctx, "reports")
    x = await ctx.db.get(ReportLayout, layout_id)
    if not x:
        raise not_found("Report layout")
    s = await ctx.db.get(OrgSettings, 1)
    if s.report_layout_id == x.id:
        s.report_layout_id = None  # automatic reports go back to the standard contents
    await audit(ctx.db, ctx.actor, "report_layout.delete", "report_layout", x.id, f"Report layout '{x.name}' removed", before=x.contents)
    await ctx.db.delete(x)
    await ctx.db.commit()


@router.put("/schedule")
async def update_schedule(body: ScheduleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.configure")
    require_module(ctx, "reports")
    if body.layout_id is not None and not await ctx.db.get(ReportLayout, body.layout_id):
        raise invalid("Choose a saved layout.")
    s = await ctx.db.get(OrgSettings, 1)
    before = {"daily": s.report_daily, "monthly": s.report_monthly, "per_property": s.report_per_property, "layout_id": s.report_layout_id}
    s.report_daily, s.report_monthly, s.report_per_property, s.report_layout_id = body.daily, body.monthly, body.per_property, body.layout_id
    after = body.model_dump()
    await audit(ctx.db, ctx.actor, "report_schedule.update", "settings", 1, "Automatic report settings changed", before=before, after=after)
    await ctx.db.commit()
    return after


# --- API: reports ----------------------------------------------------------------------------
class GenerateIn(BaseModel):
    kind: str  # daily | monthly | custom
    day: date | None = None
    month: str | None = None  # YYYY-MM
    start: date | None = None
    end: date | None = None
    property_id: int | None = None           # one property (kept for older clients)
    property_ids: list[int] = Field(default_factory=list, max_length=200)  # several properties; empty = all of the person's
    layout_id: int | None = None             # a saved layout; omitted = the organisation's usual layout
    use_standard: bool = False               # the standard contents (everything), whatever the usual layout is
    contents: ContentsIn | None = None       # contents chosen for this report only (needs reports.customise)


def _visible(ctx: Ctx, run: ReportRun, all_props: set[int]) -> bool:
    scope = set(run.property_ids) if run.property_ids else all_props
    return scope <= set(ctx.actor.property_ids)


def _contents_label(layout_name: str | None, contents: dict | None) -> str:
    if layout_name:
        return layout_name
    return rc.STANDARD_NAME if contents is None else "Chosen for this report"


@router.get("")
async def list_reports(kind: str = "", page: int = Query(1, ge=1), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.view")
    require_module(ctx, "reports")
    all_props = set((await ctx.db.scalars(select(Property.id))).all())
    q = select(ReportRun.id, ReportRun.kind, ReportRun.period_start, ReportRun.period_end, ReportRun.property_ids, ReportRun.title,
               ReportRun.summary, ReportRun.generated_at, ReportRun.generated_by_id, func.length(ReportRun.xlsx), func.length(ReportRun.pdf),
               ReportRun.layout_name, ReportRun.contents)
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
                      "totals": r.summary.get("totals", {}), "filters": r.summary.get("filters", ""), "generated_at": r.generated_at,
                      "generated_by": names.get(r.generated_by_id) if r.generated_by_id else "Scheduled", "xlsx_bytes": r[9], "pdf_bytes": r[10],
                      "contents_label": _contents_label(r.layout_name, r.contents)})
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
    wanted = sorted(set(body.property_ids) | ({body.property_id} if body.property_id else set()))
    for pid in wanted:
        a.require_property(pid)
    props = wanted or (None if a.scope_all else sorted(a.property_ids))

    settings = await ctx.db.get(OrgSettings, 1)
    if body.contents is not None:
        if not a.can("reports.customise"):
            raise AppError(403, "FORBIDDEN", "Your role can create reports with a saved layout but cannot choose their contents.")
        contents, layout_name = await rc.normalise(ctx.db, body.contents.model_dump()), None
        if rc.is_standard(contents):
            layout_name = rc.STANDARD_NAME
    elif body.use_standard:
        contents, layout_name = dict(rc.STANDARD), rc.STANDARD_NAME
    elif body.layout_id:
        layout = await ctx.db.get(ReportLayout, body.layout_id)
        if not layout:
            raise invalid("That report layout no longer exists. Choose another.")
        contents, layout_name = await rc.normalise(ctx.db, layout.contents), layout.name
    else:
        contents, layout_name = await scheduled_contents(ctx.db, settings)
    run = await generate(ctx.db, kind=body.kind, start=start, end=end, property_ids=props, tz=tz, org_name=settings.org_name,
                         generated_by=a.user_id, contents=contents, layout_name=layout_name)
    await audit(ctx.db, a, "report.generate", "report", run.id, run.title)
    await ctx.db.commit()
    return {"id": run.id, "title": run.title, "formats": [f for f in ("xlsx", "pdf") if (run.xlsx if f == "xlsx" else run.pdf)]}


@router.get("/{report_id}/download")
async def download(report_id: int, format: str = Query("xlsx", pattern="^(xlsx|pdf)$"), ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("reports.view")
    require_module(ctx, "reports")
    run = await ctx.db.get(ReportRun, report_id)
    all_props = set((await ctx.db.scalars(select(Property.id))).all())
    if not run or not _visible(ctx, run, all_props):
        raise not_found("Report")
    data = run.pdf if format == "pdf" else run.xlsx
    if data is None:
        raise AppError(404, "NOT_FOUND", f"This report was created without {'a PDF' if format == 'pdf' else 'an Excel'} version.")
    stem = f"propdesk-{run.kind}-{run.period_start:%Y%m%d}" + (f"-{run.period_end:%Y%m%d}" if run.period_end != run.period_start else "")
    if format == "pdf":
        return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{stem}.pdf"'})
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})
