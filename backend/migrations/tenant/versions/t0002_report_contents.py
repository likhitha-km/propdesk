"""configurable report contents

Revision ID: t0002
Revises: t0001
Create Date: 2026-11-28 10:00:00

- report_layouts: saved choices of sections, ticket-list columns, formats and filters
- report_runs: remember the contents used; Excel or PDF may be left out
- org_settings: which automatic reports are produced and with which layout
- roles: the two new report permissions for roles that already handle reports
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "t0002"
down_revision = "t0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "report_layouts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("contents", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.add_column("report_runs", sa.Column("contents", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("report_runs", sa.Column("layout_name", sa.String(length=80), nullable=True))
    op.alter_column("report_runs", "xlsx", existing_type=sa.LargeBinary(), nullable=True)
    op.alter_column("report_runs", "pdf", existing_type=sa.LargeBinary(), nullable=True)

    op.add_column("org_settings", sa.Column("report_daily", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("org_settings", sa.Column("report_monthly", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("org_settings", sa.Column("report_per_property", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("org_settings", sa.Column("report_layout_id", sa.Integer(), nullable=True))
    op.create_foreign_key("org_settings_report_layout_fk", "org_settings", "report_layouts", ["report_layout_id"], ["id"], ondelete="SET NULL")

    # Roles that already receive reports may now choose their contents; the owner role and
    # organisation-wide report roles may also set up layouts and the automatic reports.
    op.execute("""UPDATE roles SET permissions = array_append(permissions, 'reports.customise'::varchar)
                  WHERE (is_protected OR 'reports.view' = ANY(permissions)) AND NOT ('reports.customise' = ANY(permissions))""")
    op.execute("""UPDATE roles SET permissions = array_append(permissions, 'reports.configure'::varchar)
                  WHERE (is_protected OR ('reports.view' = ANY(permissions) AND property_scope = 'all'))
                    AND NOT ('reports.configure' = ANY(permissions))""")


def downgrade() -> None:
    op.execute("UPDATE roles SET permissions = array_remove(array_remove(permissions, 'reports.customise'::varchar), 'reports.configure'::varchar)")
    op.drop_constraint("org_settings_report_layout_fk", "org_settings", type_="foreignkey")
    for c in ("report_layout_id", "report_per_property", "report_monthly", "report_daily"):
        op.drop_column("org_settings", c)
    op.execute("DELETE FROM report_runs WHERE xlsx IS NULL OR pdf IS NULL")
    op.alter_column("report_runs", "pdf", existing_type=sa.LargeBinary(), nullable=False)
    op.alter_column("report_runs", "xlsx", existing_type=sa.LargeBinary(), nullable=False)
    op.drop_column("report_runs", "layout_name")
    op.drop_column("report_runs", "contents")
    op.drop_table("report_layouts")
