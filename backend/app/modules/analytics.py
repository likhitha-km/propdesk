"""Operational metrics computed from stored ticket records.

`compute_metrics` is the single source for the manager dashboard AND the daily /
monthly reports, so the same filters and dates always give the same figures.

Definitions (also shown in docs/REPORTING.md):
  * Logged          - tickets created in the period.
  * Resolved        - tickets whose resolution time falls in the period.
  * On time         - resolved tickets that did not miss the resolution target.
  * Time to resolve - resolution time minus time spent On Hold, in hours.
  * First response  - minutes from logging to the first staff response.
  * Open at end     - tickets logged before the end of the period and not yet resolved,
                      closed, cancelled or merged at that time.
  * Overdue at end  - open at end and past their resolution target at that time.
  * Sentiment       - latest stored sentiment of tickets logged in the period.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, cast, func, literal, or_, select, Date
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import ACTIVE_STATUSES, Category, OrgSettings, Property, Ticket, User

Cat = aliased(Category)


def period_bounds(tz: str, start: date, end: date) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz)
    return datetime.combine(start, time.min, z), datetime.combine(end + timedelta(days=1), time.min, z)


def _pct(n: float, d: float) -> float | None:
    return round(100 * n / d, 1) if d else None


async def compute_metrics(db: AsyncSession, *, property_ids: set[int], start: date, end: date, tz: str,
                          category_ids: list[int] | None = None, priorities: list[str] | None = None,
                          statuses: list[str] | None = None, assignee_ids: list[int] | None = None, sentiments: list[str] | None = None,
                          now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    t0, t1 = period_bounds(tz, start, end)
    as_of = min(now, t1)
    live = now <= t1
    settings = await db.get(OrgSettings, 1)
    at_risk_pct = settings.at_risk_percent if settings else 75

    scope = [Ticket.property_id.in_(property_ids or {-1})]
    if category_ids:
        scope.append(or_(Ticket.category_id.in_(category_ids), Ticket.subcategory_id.in_(category_ids)))
    if priorities:
        scope.append(Ticket.priority.in_(priorities))
    if statuses:
        scope.append(Ticket.status.in_(statuses))
    if assignee_ids:
        scope.append(Ticket.assignee_id.in_(assignee_ids))
    if sentiments:
        scope.append(Ticket.sentiment.in_(sentiments))
    created_in = and_(*scope, Ticket.created_at >= t0, Ticket.created_at < t1)
    resolved_at = func.coalesce(Ticket.resolved_at, Ticket.closed_at)
    resolved_in = and_(*scope, Ticket.status.in_(("resolved", "closed")), resolved_at >= t0, resolved_at < t1)
    terminal_at = func.coalesce(Ticket.resolved_at, Ticket.closed_at, Ticket.cancelled_at, Ticket.created_at)
    open_at_end = and_(*scope, Ticket.created_at < as_of,
                       or_(Ticket.status.in_(ACTIVE_STATUSES), terminal_at >= as_of))
    hours = (func.extract("epoch", resolved_at - Ticket.created_at) / 3600.0) - (Ticket.hold_minutes / 60.0)

    async def one(q):
        return (await db.execute(q)).one()

    # Headline figures
    logged, logged_urgent, logged_negative, analysed = await one(select(
        func.count(), func.count().filter(Ticket.priority == "Urgent"),
        func.count().filter(Ticket.sentiment == "Negative"), func.count().filter(Ticket.sentiment.is_not(None))).where(created_in))
    resolved, on_time, avg_hours, median_hours, avg_rating, rated = await one(select(
        func.count(), func.count().filter(Ticket.resolve_breached.is_(False)), func.avg(hours),
        func.percentile_cont(0.5).within_group(hours), func.avg(Ticket.rating), func.count(Ticket.rating)).where(resolved_in))
    first_resp = func.extract("epoch", Ticket.first_response_at - Ticket.created_at) / 60.0
    responded, responded_on_time, avg_first_response = await one(select(
        func.count(), func.count().filter(Ticket.respond_breached.is_(False)), func.avg(first_resp))
        .where(created_in, Ticket.first_response_at.is_not(None)))
    open_end, overdue_end = await one(select(func.count(), func.count().filter(Ticket.resolve_due_at < as_of)).where(open_at_end))
    respond_breaches, resolve_breaches = await one(select(
        func.count().filter(and_(Ticket.respond_breached_at >= t0, Ticket.respond_breached_at < t1)),
        func.count().filter(and_(Ticket.resolve_breached_at >= t0, Ticket.resolve_breached_at < t1))).where(*scope))
    escalated = await db.scalar(select(func.count()).where(*scope, Ticket.escalated_at >= t0, Ticket.escalated_at < t1))

    live_block = None
    if live:
        active = and_(*scope, Ticket.status.in_(ACTIVE_STATUSES))
        at_risk = and_(Ticket.status != "on_hold", Ticket.resolve_breached.is_(False), Ticket.resolve_due_at >= now,
                       literal(now) >= Ticket.created_at + (Ticket.resolve_due_at - Ticket.created_at) * (at_risk_pct / 100.0))
        o, unassigned, on_hold, in_progress, esc, urgent, approaching, overdue, review, neg = await one(select(
            func.count(), func.count().filter(Ticket.assignee_id.is_(None)), func.count().filter(Ticket.status == "on_hold"),
            func.count().filter(Ticket.status == "in_progress"), func.count().filter(Ticket.escalation_level > 0),
            func.count().filter(Ticket.priority == "Urgent"), func.count().filter(at_risk),
            func.count().filter(or_(Ticket.resolve_breached.is_(True), Ticket.resolve_due_at < now)),
            func.count().filter(Ticket.needs_category_review.is_(True)), func.count().filter(Ticket.sentiment == "Negative")).where(active))
        live_block = {"open": o, "unassigned": unassigned, "on_hold": on_hold, "in_progress": in_progress, "escalated": esc, "urgent": urgent,
                      "approaching_target": approaching, "overdue": overdue, "needs_category_review": review, "negative_sentiment": neg}

    # Breakdowns
    async def grouped(key, label, cond, extra=()):
        rows = (await db.execute(select(key, label, func.count(), *extra).where(cond).group_by(key, label).order_by(func.count().desc()))).all()
        return rows

    by_status = dict((await db.execute(select(Ticket.status, func.count()).where(created_in).group_by(Ticket.status))).all())
    by_priority = dict((await db.execute(select(Ticket.priority, func.count()).where(created_in).group_by(Ticket.priority))).all())
    by_channel = dict((await db.execute(select(Ticket.channel, func.count()).where(created_in).group_by(Ticket.channel))).all())
    sentiment = dict((await db.execute(select(Ticket.sentiment, func.count()).where(created_in, Ticket.sentiment.is_not(None))
                                       .group_by(Ticket.sentiment))).all())

    props = {p.id: p for p in (await db.scalars(select(Property).where(Property.id.in_(property_ids or {-1})))).all()}
    p_logged = dict((await db.execute(select(Ticket.property_id, func.count()).where(created_in).group_by(Ticket.property_id))).all())
    p_neg = dict((await db.execute(select(Ticket.property_id, func.count()).where(created_in, Ticket.sentiment == "Negative")
                                   .group_by(Ticket.property_id))).all())
    p_res = {pid: (n, ok, h) for pid, n, ok, h in (await db.execute(select(Ticket.property_id, func.count(),
             func.count().filter(Ticket.resolve_breached.is_(False)), func.avg(hours)).where(resolved_in).group_by(Ticket.property_id))).all()}
    p_open = {pid: (n, od) for pid, n, od in (await db.execute(select(Ticket.property_id, func.count(),
              func.count().filter(Ticket.resolve_due_at < as_of)).where(open_at_end).group_by(Ticket.property_id))).all()}
    by_property = []
    for pid, p in sorted(props.items(), key=lambda kv: kv[1].name):
        n, ok, h = p_res.get(pid, (0, 0, None))
        o, od = p_open.get(pid, (0, 0))
        by_property.append({"property_id": pid, "name": p.name, "code": p.code, "logged": p_logged.get(pid, 0), "resolved": n,
                            "on_time_percent": _pct(ok, n), "avg_hours_to_resolve": round(h, 1) if h is not None else None,
                            "open_at_end": o, "overdue_at_end": od, "negative": p_neg.get(pid, 0),
                            "negative_percent": _pct(p_neg.get(pid, 0), p_logged.get(pid, 0))})

    c_logged = {cid: (name, n) for cid, name, n in (await db.execute(select(Ticket.category_id, Cat.name, func.count())
               .outerjoin(Cat, Cat.id == Ticket.category_id).where(created_in).group_by(Ticket.category_id, Cat.name))).all()}
    c_res = {cid: (n, ok, h) for cid, n, ok, h in (await db.execute(select(Ticket.category_id, func.count(),
             func.count().filter(Ticket.resolve_breached.is_(False)), func.avg(hours)).where(resolved_in).group_by(Ticket.category_id))).all()}
    c_open = dict((await db.execute(select(Ticket.category_id, func.count()).where(open_at_end).group_by(Ticket.category_id))).all())
    c_neg = dict((await db.execute(select(Ticket.category_id, func.count()).where(created_in, Ticket.sentiment == "Negative")
                                   .group_by(Ticket.category_id))).all())
    cat_names = dict((await db.execute(select(Category.id, Category.name).where(Category.parent_id.is_(None)))).all())
    by_category = []
    for cid in sorted(set(c_logged) | set(c_res) | set(c_open), key=lambda c: -(c_logged.get(c, (None, 0))[1])):
        n, ok, h = c_res.get(cid, (0, 0, None))
        by_category.append({"category_id": cid, "name": cat_names.get(cid, "Not categorised") if cid else "Not categorised",
                            "logged": c_logged.get(cid, (None, 0))[1], "resolved": n, "on_time_percent": _pct(ok, n),
                            "avg_hours_to_resolve": round(h, 1) if h is not None else None, "open_at_end": c_open.get(cid, 0),
                            "negative": c_neg.get(cid, 0)})

    Sub = aliased(Category)
    top_issues = [{"name": f"{c} / {s}" if s else (c or "Not categorised"), "count": n} for c, s, n in (await db.execute(
        select(Cat.name, Sub.name, func.count()).select_from(Ticket).outerjoin(Cat, Cat.id == Ticket.category_id).outerjoin(Sub, Sub.id == Ticket.subcategory_id)
        .where(created_in).group_by(Cat.name, Sub.name).order_by(func.count().desc()).limit(8))).all()]

    staff_rows = (await db.execute(select(User.id, User.full_name, func.count(), func.count().filter(Ticket.resolve_breached.is_(False)), func.avg(hours))
                                   .select_from(Ticket).join(User, User.id == Ticket.assignee_id).where(resolved_in).group_by(User.id, User.full_name))).all()
    staff_open = dict((await db.execute(select(Ticket.assignee_id, func.count()).where(*scope, Ticket.status.in_(ACTIVE_STATUSES))
                                        .group_by(Ticket.assignee_id))).all())
    staff_logged = {sid: (n, neg, an) for sid, n, neg, an in (await db.execute(select(
        Ticket.assignee_id, func.count(), func.count().filter(Ticket.sentiment == "Negative"), func.count().filter(Ticket.sentiment.is_not(None)))
        .where(created_in, Ticket.assignee_id.is_not(None)).group_by(Ticket.assignee_id))).all()}
    other_ids = [k for k in set(staff_open) | set(staff_logged) if k]
    open_names = dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(other_ids or [-1])))).all())

    def staff_row(sid: int, name: str, n: int = 0, ok: int = 0, h: float | None = None) -> dict:
        assigned, neg, an = staff_logged.get(sid, (0, 0, 0))
        return {"user_id": sid, "name": name, "assigned": assigned, "resolved": n, "on_time_percent": _pct(ok, n),
                "avg_hours_to_resolve": round(h, 1) if h is not None else None, "open_now": staff_open.get(sid, 0),
                "negative": neg, "negative_percent": _pct(neg, an)}

    staff = {sid: staff_row(sid, name, n, ok, h) for sid, name, n, ok, h in staff_rows}
    for sid in other_ids:
        if sid not in staff:
            staff[sid] = staff_row(sid, open_names.get(sid, ""))
    staff_list = sorted(staff.values(), key=lambda s: (-s["resolved"], -s["open_now"], -s["assigned"], s["name"]))

    # Trend (daily, or monthly for long ranges), in the organisation's time zone.
    days = (end - start).days + 1
    unit = "day" if days <= 62 else "month"
    local_created = func.date_trunc(unit, func.timezone(tz, Ticket.created_at))
    local_resolved = func.date_trunc(unit, func.timezone(tz, resolved_at))
    created_trend = {d: (n, neg, an) for d, n, neg, an in (await db.execute(select(
        cast(local_created, Date), func.count(), func.count().filter(Ticket.sentiment == "Negative"), func.count().filter(Ticket.sentiment.is_not(None)))
        .where(created_in).group_by(cast(local_created, Date)))).all()}
    resolved_trend = dict((await db.execute(select(cast(local_resolved, Date), func.count()).where(resolved_in).group_by(cast(local_resolved, Date)))).all())
    buckets = []
    d = start if unit == "day" else start.replace(day=1)
    while d <= end:
        n, neg, an = created_trend.get(d, (0, 0, 0))
        buckets.append({"date": d.isoformat(), "logged": n, "resolved": resolved_trend.get(d, 0), "negative": neg, "negative_percent": _pct(neg, an)})
        d = d + timedelta(days=1) if unit == "day" else (d.replace(day=28) + timedelta(days=4)).replace(day=1)

    return {
        "period": {"start": start.isoformat(), "end": end.isoformat(), "timezone": tz, "as_of": as_of.isoformat(), "live": live},
        "totals": {
            "logged": logged, "resolved": resolved, "resolved_on_time": on_time, "on_time_percent": _pct(on_time, resolved),
            "avg_hours_to_resolve": round(avg_hours, 1) if avg_hours is not None else None,
            "median_hours_to_resolve": round(median_hours, 1) if median_hours is not None else None,
            "responded": responded, "response_on_time_percent": _pct(responded_on_time, responded),
            "avg_first_response_mins": round(avg_first_response) if avg_first_response is not None else None,
            "open_at_end": open_end, "overdue_at_end": overdue_end, "response_breaches": respond_breaches, "resolution_breaches": resolve_breaches,
            "escalated": escalated or 0, "urgent_logged": logged_urgent, "negative": logged_negative, "analysed": analysed,
            "negative_percent": _pct(logged_negative, analysed), "avg_rating": round(float(avg_rating), 2) if avg_rating is not None else None,
            "rated": rated,
        },
        "live": live_block,
        "by_status": by_status, "by_priority": by_priority, "by_channel": by_channel, "sentiment": sentiment,
        "by_property": by_property, "by_category": by_category, "top_issues": top_issues, "staff": staff_list,
        "trend": {"unit": unit, "points": buckets},
    }
