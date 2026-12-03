export type Priority = "Urgent" | "High" | "Normal" | "Low";
export type Sentiment = "Positive" | "Neutral" | "Negative";
export type Status = "new" | "assigned" | "in_progress" | "on_hold" | "resolved" | "closed" | "reopened" | "cancelled" | "duplicate";
export type SlaState = "within" | "at_risk" | "breached" | "paused" | "met" | "missed" | "none";
export const PRIORITIES: Priority[] = ["Urgent", "High", "Normal", "Low"];
export const STATUS_LABEL: Record<Status, string> = {
  new: "New", assigned: "Assigned", in_progress: "In Progress", on_hold: "On Hold", resolved: "Resolved", closed: "Closed",
  reopened: "Reopened", cancelled: "Cancelled", duplicate: "Duplicate",
};
export const ACTIVE: Status[] = ["new", "assigned", "in_progress", "on_hold", "reopened"];
export const CHANNELS = ["Phone call", "Walk-in", "Email", "Chat", "Portal", "Staff observation"];

export type Me = {
  account: { email: string; name: string; is_platform_admin: boolean; must_change_password: boolean };
  memberships: { id: string; name: string; short_name: string; licence_valid: boolean }[];
  organisation: { id: string; name: string; short_name: string; timezone: string; at_risk_percent?: number } | null;
  licence: { valid: boolean; plan: string; valid_until: string; days_left: number; modules: string[]; reason: string; max_sites: number; max_users: number } | null;
  user: { id: number; name: string; email: string; role: string; permissions: string[]; scope_all: boolean; property_ids: number[]; department: string | null; availability: string; availability_until: string | null } | null;
  permission_catalogue: { key: string; group: string; label: string }[];
};

export type Sla = { state: SlaState; remaining_mins: number | null; percent_elapsed: number | null; respond: string };
export type Ref = { id: number; name: string };
export type PropertyRef = { id: number; name: string; code: string };

export type TicketRow = {
  number: string; subject: string; status: Status; status_label: string; priority: Priority; sentiment: Sentiment | null;
  category: string | null; subcategory: string | null; property: PropertyRef; unit: string | null; common_area: string | null;
  resident: string | null; caller_name: string; assignee: Ref | null; created_at: string; resolve_due_at: string | null; sla: Sla;
  escalation_level: number; needs_category_review: boolean; analysis_status: string; channel: string;
};
export type Page<T> = { total: number; page: number; page_size: number; items: T[] };

export type TicketDetail = {
  number: string; subject: string; description: string; status: Status; status_label: string; priority: Priority; priority_source: string;
  severity: string | null; channel: string; caller_name: string; caller_phone: string; property: PropertyRef;
  unit: { id: number; code: string; block: string } | null; common_area: Ref | null;
  resident: { id: number; name: string; phone: string; email: string; type: string } | null;
  lease: { id: number; reference: string; status: string; start_date: string; end_date: string | null } | null;
  resident_history: { number: string; subject: string; status: string; sentiment: Sentiment | null; created_at: string }[];
  category: Ref | null; subcategory: Ref | null; category_source: string; category_confidence: number | null; needs_category_review: boolean;
  category_alternatives: { category_id: number; name: string; confidence: number }[];
  sentiment: Sentiment | null; sentiment_confidence: number | null; sentiment_score: number | null; urgency_signals: string[]; analysis_status: string;
  assignee: Ref | null; backup: Ref | null; created_by: string | null; department_id: number | null;
  created_at: string; updated_at: string; assigned_at: string | null; first_response_at: string | null; resolved_at: string | null; closed_at: string | null;
  cancelled_at: string | null; reopened_at: string | null; respond_due_at: string | null; resolve_due_at: string | null;
  respond_breached: boolean; resolve_breached: boolean; hold_minutes: number; hold_reason: string; sla: Sla;
  escalation_level: number; escalation_state: string; escalation_reason: string; escalated_at: string | null;
  resolution_notes: string; rating: number | null; is_imported: boolean; legacy: Record<string, string> | null;
  comments: { id: number; kind: "reply" | "note" | "resolution"; body: string; author: string; sentiment: Sentiment | null; sentiment_confidence: number | null; created_at: string }[];
  events: { id: number; type: string; source: string; summary: string; actor: string | null; created_at: string }[];
  assignments: { assignee: string | null; backup: string | null; reason: string; explanation: string; assigned_by: string | null; assigned_at: string; released_at: string | null }[];
  allowed_actions: string[];
};

export type Property = PropertyRef & { address: string; city: string; property_type: string; office_phone: string; active: boolean; units?: number; open_tickets?: number; residents?: number };
export type Category = { id: number; name: string; parent_id: number | null; description: string; department_id: number | null; default_priority: Priority; active: boolean; sort_order: number };
export type Department = { id: number; name: string; description: string; active: boolean };
export type Staff = {
  id: number; name: string; email: string; phone: string; title: string; active: boolean;
  role: { id: number; name: string; receives_tickets: boolean }; department: Ref | null;
  availability: "available" | "busy" | "on_leave" | "off_duty"; availability_until: string | null; availability_note: string;
  property_ids: number[]; all_properties: boolean; skill_category_ids: number[]; max_open_tickets: number | null;
  open_tickets: number; resolved_30d: number; resolved_on_time_30d: number; last_assigned_at: string | null;
};
export type Role = { id: number; name: string; description: string; permissions: string[]; property_scope: "all" | "assigned"; is_protected: boolean; users: number };
export type Rule = { id: number; name: string; property_id: number | null; category_id: number | null; department_id: number | null; primary_user_id: number | null; backup_user_ids: number[]; use_team_pool: boolean; manager_user_id: number | null; position: number; active: boolean };
export type Notice = { id: number; kind: string; severity: "info" | "warning" | "critical"; title: string; body: string; ticket_number: string | null; read: boolean; created_at: string };

export type ResidentHit = { id: number; name: string; phone: string; email: string; type: string; property: PropertyRef; unit: { id: number; code: string } | null;
  lease: { id: number; reference: string; start_date: string; end_date: string | null } | null };

export type Metrics = {
  period: { start: string; end: string; timezone: string; as_of: string; live: boolean };
  totals: Record<string, number | null>;
  live: Record<string, number> | null;
  by_status: Record<string, number>; by_priority: Record<string, number>; by_channel: Record<string, number>; sentiment: Record<string, number>;
  by_property: { property_id: number; name: string; code: string; logged: number; resolved: number; on_time_percent: number | null; avg_hours_to_resolve: number | null; open_at_end: number; overdue_at_end: number; negative: number; negative_percent: number | null }[];
  by_category: { category_id: number | null; name: string; logged: number; resolved: number; on_time_percent: number | null; avg_hours_to_resolve: number | null; open_at_end: number; negative: number }[];
  top_issues: { name: string; count: number }[];
  staff: { user_id: number; name: string; assigned: number; resolved: number; on_time_percent: number | null; avg_hours_to_resolve: number | null;
    open_now: number; negative: number; negative_percent: number | null }[];
  trend: { unit: "day" | "month"; points: { date: string; logged: number; resolved: number; negative: number; negative_percent: number | null }[] };
};

export type ReportContents = { sections: string[]; columns: string[]; formats: string[]; category_ids: number[]; priorities: string[] };
export type ReportLayout = { id: number; name: string; description: string; contents: ReportContents; updated_at: string };
export type ReportSetup = {
  sections: { key: string; label: string; description: string; formats: string[] }[];
  columns: { key: string; label: string; required: boolean }[];
  formats: { key: string; label: string }[];
  priorities: string[];
  standard: ReportContents; standard_name: string;
  layouts: ReportLayout[];
  schedule: { daily: boolean; monthly: boolean; per_property: boolean; layout_id: number | null };
  can_customise: boolean; can_configure: boolean;
};
