"""Store attachments under drafts or confirmed leads.

Revision ID: 87d20a6f9c51
Revises: 09bf72c8e31a
"""

import sqlalchemy as sa
from alembic import op

revision = "87d20a6f9c51"
down_revision = "09bf72c8e31a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lead_attachments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("position", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("draft_chat_id", sa.BigInteger()),
        sa.Column("draft_user_id", sa.BigInteger()),
        sa.Column("lead_id", sa.Text(), sa.ForeignKey("leads.id", ondelete="CASCADE")),
        sa.ForeignKeyConstraint(
            ["draft_chat_id", "draft_user_id"],
            ["lead_drafts.chat_id", "lead_drafts.telegram_user_id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(lead_id IS NULL AND draft_chat_id IS NOT NULL"
            " AND draft_user_id IS NOT NULL)"
            " OR (lead_id IS NOT NULL AND draft_chat_id IS NULL"
            " AND draft_user_id IS NULL)",
            name="ck_lead_attachment_owner",
        ),
        sa.CheckConstraint(
            "size = octet_length(content) AND size BETWEEN 1 AND 20000000",
            name="ck_lead_attachment_size",
        ),
    )
    op.create_index(
        "ix_lead_attachments_draft",
        "lead_attachments",
        ["draft_chat_id", "draft_user_id", "position"],
    )
    op.create_index(
        "ix_lead_attachments_lead", "lead_attachments", ["lead_id", "position"]
    )


def downgrade() -> None:
    op.drop_table("lead_attachments")
