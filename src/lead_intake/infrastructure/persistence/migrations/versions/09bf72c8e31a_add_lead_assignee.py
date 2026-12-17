"""Store the manager responsible for a confirmed lead.

Revision ID: 09bf72c8e31a
Revises: 71aa6c29d50e
"""

import sqlalchemy as sa
from alembic import op

revision = "09bf72c8e31a"
down_revision = "71aa6c29d50e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("display_name", sa.Text()))
    op.add_column("leads", sa.Column("assignee_id", sa.BigInteger()))
    op.create_foreign_key(
        "fk_leads_assignee",
        "leads",
        "users",
        ["assignee_id"],
        ["telegram_user_id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_leads_assignee_id", "leads", ["assignee_id"])


def downgrade() -> None:
    op.drop_index("ix_leads_assignee_id", table_name="leads")
    op.drop_constraint("fk_leads_assignee", "leads", type_="foreignkey")
    op.drop_column("leads", "assignee_id")
    op.drop_column("users", "display_name")
