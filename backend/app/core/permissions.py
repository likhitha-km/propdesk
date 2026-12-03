"""Permission catalogue.

Organisations build their own roles (names, responsibilities, scope) from these
fixed permission keys. Labels are business language shown in the role editor.
"""

PERMISSIONS: list[tuple[str, str, str]] = [
    # key, group, label
    ("tickets.create", "Tickets", "Log calls and create tickets"),
    ("tickets.view_all", "Tickets", "See every ticket at their properties (otherwise only their own and their team's)"),
    ("tickets.work", "Tickets", "Receive tickets and work on them (replies, progress, resolution)"),
    ("tickets.edit", "Tickets", "Update any ticket at their properties"),
    ("tickets.assign", "Tickets", "Assign and reassign tickets"),
    ("tickets.reclassify", "Tickets", "Correct a ticket's category and priority"),
    ("tickets.close", "Tickets", "Close, cancel and reopen tickets"),
    ("dashboard.view", "Oversight", "View the manager dashboard"),
    ("reports.view", "Oversight", "View and download daily and monthly reports"),
    ("reports.customise", "Oversight", "Choose what goes into the reports they create (sections, columns, filters, Excel or PDF)"),
    ("reports.configure", "Oversight", "Set up report layouts and what the automatic daily and monthly reports include"),
    ("alerts.escalations", "Oversight", "Receive escalations and service level alerts"),
    ("residents.view", "Records", "Look up residents, units and leases"),
    ("residents.manage", "Records", "Add and edit residents, units and leases"),
    ("staff.manage", "Administration", "Manage staff, availability and property access"),
    ("allocation.manage", "Administration", "Configure allocation rules"),
    ("settings.manage", "Administration", "Configure properties, categories, service levels and organisation settings"),
    ("roles.manage", "Administration", "Manage roles and permissions"),
    ("history.import", "Administration", "Import historical tickets"),
    ("audit.view", "Administration", "View the audit history"),
]

ALL_KEYS = [k for k, _, _ in PERMISSIONS]
VALID = set(ALL_KEYS)

# Permissions the protected owner role always keeps, so an organisation can never lock itself out.
OWNER_REQUIRED = {"roles.manage", "staff.manage", "settings.manage"}


def default_roles() -> list[dict]:
    """Starting roles for a new organisation. Every one can be renamed, edited or removed."""
    return [
        {"name": "Organisation Administrator", "property_scope": "all", "is_protected": True,
         "description": "Runs PropDesk for the organisation: staff, roles, properties, categories, service levels and allocation.",
         "permissions": ALL_KEYS},
        {"name": "Regional Manager", "property_scope": "all", "is_protected": False,
         "description": "Oversees every property: dashboard, reports, escalations and reassignment.",
         "permissions": ["tickets.create", "tickets.view_all", "tickets.edit", "tickets.assign", "tickets.reclassify", "tickets.close",
                         "dashboard.view", "reports.view", "reports.customise", "reports.configure", "alerts.escalations", "residents.view", "audit.view"]},
        {"name": "Property Manager", "property_scope": "assigned", "is_protected": False,
         "description": "Manages assigned properties: monitors tickets, reassigns work, handles escalations and staff availability.",
         "permissions": ["tickets.create", "tickets.view_all", "tickets.edit", "tickets.assign", "tickets.reclassify", "tickets.close",
                         "dashboard.view", "reports.view", "reports.customise", "alerts.escalations", "residents.view", "residents.manage",
                         "staff.manage", "allocation.manage"]},
        {"name": "Helpdesk Executive", "property_scope": "assigned", "is_protected": False,
         "description": "Takes resident calls, logs tickets, updates residents on progress and keeps records current.",
         "permissions": ["tickets.create", "tickets.view_all", "tickets.edit", "tickets.reclassify", "residents.view", "residents.manage"]},
        {"name": "Field Staff", "property_scope": "assigned", "is_protected": False,
         "description": "Maintenance, housekeeping, security and other department staff who receive and resolve tickets.",
         "permissions": ["tickets.work", "tickets.create", "residents.view"]},
    ]
