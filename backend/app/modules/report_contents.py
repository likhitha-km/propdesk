"""What a report contains: sections, ticket-list columns, file formats and filters.

A "contents" value is a plain dict, stored on saved layouts and on every report run:

    {"sections": [...], "columns": [...], "formats": ["xlsx", "pdf"], "category_ids": [], "priorities": []}

Empty category_ids / priorities mean "all". The standard contents include everything, which is
exactly what reports contained before contents became configurable.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import invalid
from app.models import PRIORITIES, Category

FORMATS = {"xlsx": "Excel", "pdf": "PDF"}

# key, label, description, formats the section appears in
SECTIONS: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("summary", "Headline figures", "Tickets logged and resolved, on-time rates, time to resolve, open and overdue tickets", ("xlsx", "pdf")),
    ("counts", "Status, priority and sentiment counts", "How many tickets were logged in each status, priority and sentiment", ("xlsx", "pdf")),
    ("trend", "Trend over the period", "Tickets logged, resolved and with negative sentiment per day (per month for long periods)", ("xlsx", "pdf")),
    ("by_property", "By property", "Logged, resolved, on time, open, overdue and negative sentiment for each property", ("xlsx", "pdf")),
    ("by_category", "By category", "The same figures for each category", ("xlsx", "pdf")),
    ("top_issues", "Most reported issues", "The eight most common category and sub-category combinations", ("xlsx", "pdf")),
    ("staff", "Staff performance", "Tickets assigned, resolved, on time, open now and negative sentiment for each staff member", ("xlsx", "pdf")),
    ("tickets_logged", "List of tickets logged", "Every ticket logged in the period, with the columns chosen below", ("xlsx",)),
    ("open_at_end", "List of tickets still open", "Every ticket still open at the end of the period, with the columns chosen below", ("xlsx",)),
]
SECTION_KEYS = [k for k, *_ in SECTIONS]
LIST_SECTIONS = {"tickets_logged", "open_at_end"}

# key, label (column order follows the previous Excel ticket log)
COLUMNS: list[tuple[str, str]] = [
    ("number", "Ticket number"), ("logged_at", "Logged at"), ("channel", "Channel"), ("category", "Category"),
    ("subcategory", "Sub-category"), ("subject", "Subject"), ("description", "Description"), ("priority", "Priority"),
    ("severity", "Severity"), ("status", "Status"), ("unit", "Unit"), ("location", "Location / asset"), ("resident", "Resident"),
    ("assignee", "Assigned to"), ("response_due", "Response due"), ("first_response", "First response"),
    ("resolution_due", "Resolution due"), ("resolved", "Resolved"), ("closed", "Closed"),
    ("response_missed", "Response target missed"), ("resolution_missed", "Resolution target missed"), ("escalation", "Escalation"),
    ("hold_minutes", "Minutes on hold"), ("rating", "Rating"), ("sentiment", "Sentiment"), ("property", "Property"),
]
COLUMN_KEYS = [k for k, _ in COLUMNS]
COLUMN_LABEL = dict(COLUMNS)
REQUIRED_COLUMNS = {"number"}  # a ticket list without ticket numbers cannot be traced back

STANDARD: dict = {"sections": SECTION_KEYS, "columns": COLUMN_KEYS, "formats": list(FORMATS), "category_ids": [], "priorities": []}
STANDARD_NAME = "Standard (everything)"


def catalogue() -> dict:
    return {
        "sections": [{"key": k, "label": lab, "description": d, "formats": list(f)} for k, lab, d, f in SECTIONS],
        "columns": [{"key": k, "label": lab, "required": k in REQUIRED_COLUMNS} for k, lab in COLUMNS],
        "formats": [{"key": k, "label": lab} for k, lab in FORMATS.items()],
        "priorities": list(PRIORITIES),
        "standard": STANDARD, "standard_name": STANDARD_NAME,
    }


async def normalise(db: AsyncSession, raw: dict | None) -> dict:
    """Validates contents and puts every list in its canonical order. Raises a plain-language error."""
    if not raw:
        return dict(STANDARD)
    sections = [k for k in SECTION_KEYS if k in set(raw.get("sections") or [])]
    formats = [k for k in FORMATS if k in set(raw.get("formats") or [])]
    columns = [k for k in COLUMN_KEYS if k in set(raw.get("columns") or []) | REQUIRED_COLUMNS]
    unknown = (set(raw.get("sections") or []) - set(SECTION_KEYS)) | (set(raw.get("formats") or []) - set(FORMATS)) \
        | (set(raw.get("columns") or []) - set(COLUMN_KEYS))
    if unknown:
        raise invalid("The report contents include an option that no longer exists. Please choose again.")
    if not formats:
        raise invalid("Choose Excel, PDF or both.")
    if not sections:
        raise invalid("Choose at least one thing to include in the report.")
    by_key = {k: f for k, _, _, f in SECTIONS}
    for fmt in formats:
        if not any(fmt in by_key[s] for s in sections):
            raise invalid(f"The {FORMATS[fmt]} version would be empty: ticket lists are only in Excel. "
                          f"Add a summary section or untick {FORMATS[fmt]}.")
    priorities = [p for p in PRIORITIES if p in set(raw.get("priorities") or [])]
    if set(raw.get("priorities") or []) - set(PRIORITIES):
        raise invalid("Unknown priority.")
    cat_ids = sorted({int(c) for c in (raw.get("category_ids") or [])})
    if cat_ids:
        found = set((await db.scalars(select(Category.id).where(Category.id.in_(cat_ids), Category.parent_id.is_(None)))).all())
        if found != set(cat_ids):
            raise invalid("One of the chosen categories no longer exists.")
    return {"sections": sections, "columns": columns, "formats": formats, "category_ids": cat_ids, "priorities": priorities}


async def filters_text(db: AsyncSession, contents: dict) -> str:
    """Plain description of the report's filters, e.g. "Categories: Plumbing, Electrical · Priorities: Urgent"."""
    parts = []
    if contents.get("category_ids"):
        names = (await db.scalars(select(Category.name).where(Category.id.in_(contents["category_ids"])).order_by(Category.name))).all()
        parts.append(("Category: " if len(names) == 1 else "Categories: ") + ", ".join(names))
    if contents.get("priorities"):
        parts.append(("Priority: " if len(contents["priorities"]) == 1 else "Priorities: ") + ", ".join(contents["priorities"]))
    return " · ".join(parts)


def is_standard(contents: dict) -> bool:
    return all(contents.get(k) == STANDARD[k] for k in STANDARD)
