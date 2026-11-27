"""Shared ticket helpers: numbering, activity history, labels."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Ticket, TicketEvent

STATUS_LABEL = {"new": "New", "assigned": "Assigned", "in_progress": "In Progress", "on_hold": "On Hold", "resolved": "Resolved",
                "closed": "Closed", "reopened": "Reopened", "cancelled": "Cancelled", "duplicate": "Duplicate"}
CHANNELS = ["Phone call", "Walk-in", "Email", "Chat", "Portal", "Staff observation"]


def add_event(db: AsyncSession, t: Ticket, type_: str, source: str, summary: str, *, actor_id: int | None = None,
              detail: dict | None = None) -> None:
    db.add(TicketEvent(ticket_id=t.id, type=type_, source=source, actor_id=actor_id, summary=summary[:300], detail=detail))


async def next_number(db: AsyncSession, property_id: int, code: str) -> str:
    """Race-safe per-property numbering: SOR-00101, SOR-00102, ..."""
    n = await db.scalar(text(
        "INSERT INTO ticket_counters (property_id, next_value) VALUES (:p, 2) "
        "ON CONFLICT (property_id) DO UPDATE SET next_value = ticket_counters.next_value + 1 RETURNING next_value - 1"),
        {"p": property_id})
    return f"{code}-{int(n):05d}"


async def bump_counter_past(db: AsyncSession, property_id: int, used: int) -> None:
    await db.execute(text(
        "INSERT INTO ticket_counters (property_id, next_value) VALUES (:p, :v) "
        "ON CONFLICT (property_id) DO UPDATE SET next_value = GREATEST(ticket_counters.next_value, :v)"),
        {"p": property_id, "v": used + 1})
