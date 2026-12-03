"""Customer database schema. Every customer database has exactly these tables.

Because each customer has its own database, tables carry no customer id:
isolation is physical. Within a customer, access is limited by property
(see app/core/deps.py: Actor.property_ids).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (ARRAY, BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer,
                        LargeBinary, SmallInteger, String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)


# ---------------------------------------------------------------------------
# Organisation configuration
# ---------------------------------------------------------------------------
class OrgSettings(Base):
    """Single row (id = 1) of organisation-wide settings."""
    __tablename__ = "org_settings"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    org_name: Mapped[str] = mapped_column(String(160))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    at_risk_percent: Mapped[int] = mapped_column(SmallInteger, default=75)        # SLA "approaching" threshold
    escalate_l2_after_mins: Mapped[int] = mapped_column(Integer, default=120)   # level 1 -> level 2
    negative_alert_confidence: Mapped[float] = mapped_column(Float, default=0.70)
    category_min_confidence: Mapped[float] = mapped_column(Float, default=0.45)  # below: staff review
    auto_close_after_days: Mapped[int] = mapped_column(SmallInteger, default=3)   # resolved -> closed
    reopen_window_days: Mapped[int] = mapped_column(SmallInteger, default=7)
    default_max_open_per_staff: Mapped[int] = mapped_column(SmallInteger, default=8)
    # Automatic reports: which ones are produced and which layout decides their contents (NULL = standard).
    report_daily: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    report_monthly: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    report_per_property: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    report_layout_id: Mapped[int | None] = mapped_column(ForeignKey("report_layouts.id", ondelete="SET NULL", use_alter=True))
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())
    __table_args__ = (CheckConstraint("id = 1", name="org_settings_singleton"),
                      CheckConstraint("at_risk_percent BETWEEN 10 AND 99", name="org_settings_at_risk"))


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(300), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Role(Base):
    """Roles are fully configurable per organisation: name, responsibilities, permissions, scope."""
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(400), default="")
    permissions: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    property_scope: Mapped[str] = mapped_column(String(10), default="assigned")  # all | assigned
    is_protected: Mapped[bool] = mapped_column(Boolean, default=False)  # the owner role cannot lose admin rights
    created_at: Mapped[datetime] = ts(server_default=func.now())
    __table_args__ = (CheckConstraint("property_scope IN ('all','assigned')", name="roles_scope"),)


# ---------------------------------------------------------------------------
# Portfolio: properties, units, common areas, residents, leases
# ---------------------------------------------------------------------------
class Property(Base):
    __tablename__ = "properties"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # also the ticket number prefix, e.g. SOR
    name: Mapped[str] = mapped_column(String(160))
    address: Mapped[str] = mapped_column(String(300), default="")
    city: Mapped[str] = mapped_column(String(80), default="")
    property_type: Mapped[str] = mapped_column(String(40), default="Residential community")
    office_phone: Mapped[str] = mapped_column(String(40), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = ts(server_default=func.now())


class Unit(Base):
    __tablename__ = "units"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="RESTRICT"), index=True)
    code: Mapped[str] = mapped_column(String(30))  # e.g. B-902
    block: Mapped[str] = mapped_column(String(40), default="")
    floor: Mapped[int | None] = mapped_column(SmallInteger)
    unit_type: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(20), default="occupied")  # occupied | vacant
    __table_args__ = (UniqueConstraint("property_id", "code", name="units_property_code"),)


class CommonArea(Base):
    """Shared assets and spaces (lifts, pool, gate, STP...). Tickets can refer to these instead of a unit."""
    __tablename__ = "common_areas"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    __table_args__ = (UniqueConstraint("property_id", "name", name="common_areas_property_name"),)


class Resident(Base):
    __tablename__ = "residents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="RESTRICT"), index=True)
    full_name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(254), default="")
    resident_type: Mapped[str] = mapped_column(String(20), default="tenant")  # tenant | owner | family
    notes: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = ts(server_default=func.now())
    __table_args__ = (Index("residents_name_trgm", "full_name", postgresql_using="gin", postgresql_ops={"full_name": "gin_trgm_ops"}),
                      Index("residents_phone", "phone"))


class Lease(Base):
    __tablename__ = "leases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id", ondelete="RESTRICT"), index=True)
    resident_id: Mapped[int] = mapped_column(ForeignKey("residents.id", ondelete="RESTRICT"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | ended
    created_at: Mapped[datetime] = ts(server_default=func.now())


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------
class User(Base):
    """Staff profile inside this customer. Sign-in identity lives in the Licence Registry (account_id)."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), unique=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(40), default="")
    title: Mapped[str] = mapped_column(String(80), default="")  # e.g. "STP operator", "Lift AMC"
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"), index=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"), index=True)
    availability: Mapped[str] = mapped_column(String(20), default="available")  # available|busy|on_leave|off_duty
    availability_until: Mapped[datetime | None] = ts()
    availability_note: Mapped[str] = mapped_column(String(200), default="")
    max_open_tickets: Mapped[int | None] = mapped_column(SmallInteger)
    last_assigned_at: Mapped[datetime | None] = ts()
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = ts(server_default=func.now())

    role: Mapped[Role] = relationship(lazy="joined")
    __table_args__ = (CheckConstraint("availability IN ('available','busy','on_leave','off_duty')", name="users_availability"),)


class UserProperty(Base):
    __tablename__ = "user_properties"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True, index=True)


class UserSkill(Base):
    """Categories a staff member can handle (matched by category id, never by name)."""
    __tablename__ = "user_skills"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), primary_key=True, index=True)


# ---------------------------------------------------------------------------
# Rules: categories, service levels, allocation
# ---------------------------------------------------------------------------
class Category(Base):
    """Two-level tree: category -> sub-category. Configurable per organisation."""
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300), default="")  # helps automatic categorisation
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    default_priority: Mapped[str] = mapped_column(String(10), default="Normal")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0)
    __table_args__ = (UniqueConstraint("parent_id", "name", name="categories_parent_name"),)


class SlaPolicy(Base):
    """Response / resolution targets per priority, optionally overridden per category."""
    __tablename__ = "sla_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    priority: Mapped[str] = mapped_column(String(10))
    respond_mins: Mapped[int] = mapped_column(Integer)
    resolve_mins: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("category_id", "priority", name="sla_category_priority"),
                      Index("sla_default_priority", "priority", unique=True, postgresql_where=text("category_id IS NULL")),
                      CheckConstraint("respond_mins > 0 AND resolve_mins >= respond_mins", name="sla_positive"))


class AllocationRule(Base):
    """Property + category -> ordered primary/backup staff, with team-pool fallback.

    NULL property or category means "any". The most specific active rule wins.
    """
    __tablename__ = "allocation_rules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    property_id: Mapped[int | None] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), index=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    primary_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    backup_user_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    use_team_pool: Mapped[bool] = mapped_column(Boolean, default=True)
    manager_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())


class DeclineReason(Base):
    __tablename__ = "decline_reasons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(120), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class TicketCounter(Base):
    """Per-property ticket numbering (e.g. SOR-00101). Row-locked on use."""
    __tablename__ = "ticket_counters"
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True)
    next_value: Mapped[int] = mapped_column(Integer, default=1)


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------
ACTIVE_STATUSES = ("new", "assigned", "in_progress", "on_hold", "reopened")
ALL_STATUSES = ACTIVE_STATUSES + ("resolved", "closed", "cancelled", "duplicate")
PRIORITIES = ("Urgent", "High", "Normal", "Low")


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(24), unique=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="RESTRICT"))
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id", ondelete="RESTRICT"))
    common_area_id: Mapped[int | None] = mapped_column(ForeignKey("common_areas.id", ondelete="RESTRICT"))
    resident_id: Mapped[int | None] = mapped_column(ForeignKey("residents.id", ondelete="RESTRICT"), index=True)
    lease_id: Mapped[int | None] = mapped_column(ForeignKey("leases.id", ondelete="RESTRICT"))
    caller_name: Mapped[str] = mapped_column(String(160), default="")
    caller_phone: Mapped[str] = mapped_column(String(40), default="")
    channel: Mapped[str] = mapped_column(String(30), default="Phone call")

    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)  # the call notes as logged

    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"))
    subcategory_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"))
    category_source: Mapped[str] = mapped_column(String(12), default="pending")  # pending|auto|staff|corrected|import
    category_confidence: Mapped[float | None] = mapped_column(Float)
    needs_category_review: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[str] = mapped_column(String(10), default="Normal")
    priority_source: Mapped[str] = mapped_column(String(12), default="auto")  # auto|staff|corrected|import
    severity: Mapped[str | None] = mapped_column(String(12))  # preserved from history
    urgency_signals: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)

    sentiment: Mapped[str | None] = mapped_column(String(10))  # Positive | Neutral | Negative
    sentiment_score: Mapped[float | None] = mapped_column(Float)  # -1..1 combined over interactions
    sentiment_confidence: Mapped[float | None] = mapped_column(Float)
    analysis_status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|done|failed|skipped
    analysis_attempts: Mapped[int] = mapped_column(SmallInteger, default=0)

    status: Mapped[str] = mapped_column(String(12), default="new")
    status_before_hold: Mapped[str | None] = mapped_column(String(12))
    hold_reason: Mapped[str] = mapped_column(String(200), default="")
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    backup_assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    declined_user_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    # Timeline
    created_at: Mapped[datetime] = ts(server_default=func.now())
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())
    assigned_at: Mapped[datetime | None] = ts()
    first_response_at: Mapped[datetime | None] = ts()
    resolved_at: Mapped[datetime | None] = ts()
    closed_at: Mapped[datetime | None] = ts()
    cancelled_at: Mapped[datetime | None] = ts()
    reopened_at: Mapped[datetime | None] = ts()
    hold_started_at: Mapped[datetime | None] = ts()
    hold_minutes: Mapped[int] = mapped_column(Integer, default=0)

    # Service levels (persisted so reports never recompute history)
    respond_due_at: Mapped[datetime | None] = ts()
    resolve_due_at: Mapped[datetime | None] = ts()
    respond_breached: Mapped[bool] = mapped_column(Boolean, default=False)
    resolve_breached: Mapped[bool] = mapped_column(Boolean, default=False)
    respond_breached_at: Mapped[datetime | None] = ts()
    resolve_breached_at: Mapped[datetime | None] = ts()
    at_risk_alerted_at: Mapped[datetime | None] = ts()

    # Escalation (separate from work status)
    escalation_level: Mapped[int] = mapped_column(SmallInteger, default=0)
    escalation_state: Mapped[str] = mapped_column(String(12), default="none")  # none|waiting|acknowledged|exhausted
    escalated_at: Mapped[datetime | None] = ts()
    escalation_reason: Mapped[str] = mapped_column(String(200), default="")

    resolution_notes: Mapped[str] = mapped_column(Text, default="")
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", ondelete="SET NULL"))
    is_imported: Mapped[bool] = mapped_column(Boolean, default=False)
    legacy: Mapped[dict | None] = mapped_column(JSONB)  # raw values from historical import that could not be linked

    __table_args__ = (
        CheckConstraint(f"status IN {ALL_STATUSES}", name="tickets_status"),
        CheckConstraint(f"priority IN {PRIORITIES}", name="tickets_priority"),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="tickets_rating"),
        Index("tickets_property_created", "property_id", "created_at"),
        Index("tickets_status", "status"),
        Index("tickets_assignee_status", "assignee_id", "status"),
        Index("tickets_resolved_at", "resolved_at"),
        Index("tickets_open_due", "resolve_due_at", postgresql_where=text("status IN ('new','assigned','in_progress','on_hold','reopened')")),
        Index("tickets_analysis_pending", "created_at", postgresql_where=text("analysis_status = 'pending'")),
        Index("tickets_subject_trgm", "subject", postgresql_using="gin", postgresql_ops={"subject": "gin_trgm_ops"}),
        Index("tickets_caller_trgm", "caller_name", postgresql_using="gin", postgresql_ops={"caller_name": "gin_trgm_ops"}),
    )


class TicketComment(Base):
    """Replies, internal notes and resolution notes. Each is analysed for sentiment."""
    __tablename__ = "ticket_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(12))  # reply | note | resolution
    body: Mapped[str] = mapped_column(Text)
    sentiment: Mapped[str | None] = mapped_column(String(10))
    sentiment_score: Mapped[float | None] = mapped_column(Float)
    sentiment_confidence: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = ts(server_default=func.now())


class TicketEvent(Base):
    """Activity history for a ticket. Append-only."""
    __tablename__ = "ticket_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(10))  # staff | manager | system | auto
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    summary: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = ts(server_default=func.now())
    __table_args__ = (Index("ticket_events_ticket_created", "ticket_id", "created_at"),)


class TicketAssignment(Base):
    """Who held the ticket and why (allocation history)."""
    __tablename__ = "ticket_assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    backup_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reason: Mapped[str] = mapped_column(String(30))  # auto | backup | team_pool | manual | declined | unavailable | import | none_available
    explanation: Mapped[str] = mapped_column(String(300), default="")
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("allocation_rules.id", ondelete="SET NULL"))
    assigned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    assigned_at: Mapped[datetime] = ts(server_default=func.now())
    released_at: Mapped[datetime | None] = ts()


class AiPrediction(Base):
    """Every automatic analysis result, kept for accuracy tracking and corrections."""
    __tablename__ = "ai_predictions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    comment_id: Mapped[int | None] = mapped_column(ForeignKey("ticket_comments.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12))  # category | sentiment | urgency
    label: Mapped[str] = mapped_column(String(120))
    label_id: Mapped[int | None] = mapped_column(Integer)  # category id when kind = category
    confidence: Mapped[float | None] = mapped_column(Float)
    alternatives: Mapped[list | None] = mapped_column(JSONB)
    method: Mapped[str] = mapped_column(String(40))  # e.g. org-history-model+zero-shot, roberta-sentiment, keyword-fallback
    model_version: Mapped[str] = mapped_column(String(80), default="")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    corrected_label: Mapped[str | None] = mapped_column(String(120))
    corrected_label_id: Mapped[int | None] = mapped_column(Integer)
    corrected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    corrected_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = ts(server_default=func.now())


class ClassifierModel(Base):
    """Category model trained on this organisation's own ticket history (stays in its database)."""
    __tablename__ = "classifier_models"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trained_at: Mapped[datetime] = ts(server_default=func.now())
    samples: Mapped[int] = mapped_column(Integer)
    classes: Mapped[int] = mapped_column(Integer)
    accuracy: Mapped[float | None] = mapped_column(Float)            # held-out (grouped) accuracy, top-level category
    sub_accuracy: Mapped[float | None] = mapped_column(Float)        # held-out accuracy, sub-category
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str] = mapped_column(String(300), default="")


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(500), default="")
    dedupe_key: Mapped[str] = mapped_column(String(120))
    read_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = ts(server_default=func.now())
    __table_args__ = (UniqueConstraint("user_id", "dedupe_key", name="notifications_dedupe"),
                      Index("notifications_user_created", "user_id", "created_at"))


class ReportRun(Base):
    __tablename__ = "report_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # daily | monthly | custom
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)  # inclusive
    property_ids: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))  # NULL = all properties
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[dict] = mapped_column(JSONB)
    xlsx: Mapped[bytes | None] = mapped_column(LargeBinary)   # NULL when the contents chose PDF only
    pdf: Mapped[bytes | None] = mapped_column(LargeBinary)    # NULL when the contents chose Excel only
    contents: Mapped[dict | None] = mapped_column(JSONB)      # sections, columns, formats and filters used (NULL = standard)
    layout_name: Mapped[str | None] = mapped_column(String(80))
    generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # NULL = scheduled
    generated_at: Mapped[datetime] = ts(server_default=func.now())
    __table_args__ = (Index("report_runs_period", "kind", "period_start"),)


class ReportLayout(Base):
    """A saved choice of report contents, managed by people allowed to configure reports."""
    __tablename__ = "report_layouts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(300), default="")
    contents: Mapped[dict] = mapped_column(JSONB)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = ts(server_default=func.now())
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())


class ImportJob(Base):
    __tablename__ = "import_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    file_name: Mapped[str] = mapped_column(String(200))
    file_sha256: Mapped[str] = mapped_column(String(64))
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(12))  # validated | imported | failed
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    ready_rows: Mapped[int] = mapped_column(Integer, default=0)
    imported_rows: Mapped[int] = mapped_column(Integer, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, default=0)
    warning_rows: Mapped[int] = mapped_column(Integer, default=0)
    file_data: Mapped[bytes | None] = mapped_column(LargeBinary)  # uploaded copy, cleared after import
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = ts(server_default=func.now())
    completed_at: Mapped[datetime | None] = ts()


class ImportRow(Base):
    __tablename__ = "import_rows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    ticket_number: Mapped[str] = mapped_column(String(40), default="")
    outcome: Mapped[str] = mapped_column(String(10))  # ready | warning | skip | error | imported
    messages: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", ondelete="SET NULL"))


class AuditLog(Base):
    """Append-only record of configuration changes and important actions."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(40), default="")
    summary: Mapped[str] = mapped_column(String(300), default="")
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = ts(server_default=func.now(), index=True)
