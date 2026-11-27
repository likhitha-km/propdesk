"""Manager dashboard: reads stored records only (never calls the analysis models)."""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends

from app.core import cache
from app.core.deps import Ctx, get_ctx
from app.core.errors import invalid
from app.modules.analytics import compute_metrics

router = APIRouter(tags=["dashboard"])


def resolve_scope(ctx: Ctx, property_id: int | None) -> set[int]:
    if property_id:
        ctx.actor.require_property(property_id)
        return {property_id}
    return set(ctx.actor.property_ids)


@router.get("/dashboard")
async def dashboard(start: date | None = None, end: date | None = None, property_id: int | None = None, category_id: int | None = None,
                    priority: str | None = None, ctx: Ctx = Depends(get_ctx)):
    ctx.actor.require("dashboard.view")
    tz = ctx.actor.customer.timezone
    today = datetime.now(ZoneInfo(tz)).date()
    end = end or today
    start = start or end - timedelta(days=29)
    if start > end:
        raise invalid("The start date must be before the end date.")
    if (end - start).days > 731:
        raise invalid("Choose a range of two years or less.")
    scope = resolve_scope(ctx, property_id)
    version = await cache.get_version(ctx.actor.customer.id)
    key = None
    if version != "nocache":
        sig = hashlib.sha256(f"{sorted(scope)}|{start}|{end}|{category_id}|{priority}".encode()).hexdigest()[:24]
        key = f"dash:{ctx.actor.customer.id}:{version}:{sig}"
        if hit := await cache.get_json(key):
            return hit
    data = await compute_metrics(ctx.db, property_ids=scope, start=start, end=end, tz=tz, category_id=category_id, priority=priority)
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    if key:
        await cache.set_json(key, data, 20)
    return data
