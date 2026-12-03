"""Manager dashboard: reads stored records only (never calls the analysis models)."""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends

from app.core import cache
from app.core.deps import Ctx, get_ctx
from app.core.errors import id_list, invalid, word_list
from app.models import ALL_STATUSES, PRIORITIES
from app.modules.analytics import compute_metrics

router = APIRouter(tags=["dashboard"])

SENTIMENTS = ("Positive", "Neutral", "Negative")


def resolve_scope(ctx: Ctx, property_ids: list[int]) -> set[int]:
    """The chosen properties (each must be one the person may see), or all of theirs."""
    for pid in property_ids:
        ctx.actor.require_property(pid)
    return set(property_ids) if property_ids else set(ctx.actor.property_ids)


@router.get("/dashboard")
async def dashboard(start: date | None = None, end: date | None = None, property_id: str = "", category_id: str = "",
                    priority: str = "", status: str = "", assignee_id: str = "", sentiment: str = "", ctx: Ctx = Depends(get_ctx)):
    """property_id, category_id, priority, status, assignee_id and sentiment each take one value or several separated by commas."""
    ctx.actor.require("dashboard.view")
    tz = ctx.actor.customer.timezone
    today = datetime.now(ZoneInfo(tz)).date()
    end = end or today
    start = start or end - timedelta(days=29)
    if start > end:
        raise invalid("The start date must be before the end date.")
    if (end - start).days > 731:
        raise invalid("Choose a range of two years or less.")
    scope = resolve_scope(ctx, id_list(property_id, "property"))
    categories = id_list(category_id, "category")
    priorities = word_list(priority, PRIORITIES, "priority")
    statuses = word_list(status, ALL_STATUSES, "status")
    assignees = id_list(assignee_id, "staff member")
    sentiments = word_list(sentiment, SENTIMENTS, "sentiment")
    version = await cache.get_version(ctx.actor.customer.id)
    key = None
    if version != "nocache":
        sig = hashlib.sha256(f"{sorted(scope)}|{start}|{end}|{categories}|{priorities}|{statuses}|{sorted(assignees)}|{sentiments}".encode()).hexdigest()[:24]
        key = f"dash:{ctx.actor.customer.id}:{version}:{sig}"
        if hit := await cache.get_json(key):
            return hit
    data = await compute_metrics(ctx.db, property_ids=scope, start=start, end=end, tz=tz, category_ids=categories, priorities=priorities,
                                statuses=statuses, assignee_ids=assignees, sentiments=sentiments)
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    if key:
        await cache.set_json(key, data, 20)
    return data
