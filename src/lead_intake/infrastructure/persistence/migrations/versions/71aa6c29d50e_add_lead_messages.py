"""Store messages scoped to confirmed leads.

Revision ID: 71aa6c29d50e
Revises: 3c21d9a871bc
"""

import sqlalchemy as sa
from alembic import op

revision = "71aa6c29d50e"
down_revision = "3c21d9a871bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lead_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "lead_id",
            sa.Text(),
            sa.ForeignKey("leads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("author_username", sa.Text()),
        sa.Column("author_role", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.UniqueConstraint(
            "lead_id", "author_id", "request_id", name="uq_lead_message_request"
        ),
        sa.CheckConstraint(
            "char_length(body) BETWEEN 1 AND 2000", name="ck_lead_message_body_length"
        ),
    )
    op.create_index("ix_lead_messages_lead_id_id", "lead_messages", ["lead_id", "id"])


def downgrade() -> None:
    op.drop_table("lead_messages")
