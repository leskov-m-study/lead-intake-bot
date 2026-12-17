"""Track delivery of staff chat messages to Telegram.

Revision ID: 6a15f90cbd72
Revises: 87d20a6f9c51
"""

import sqlalchemy as sa
from alembic import op

revision = "6a15f90cbd72"
down_revision = "87d20a6f9c51"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("lead_messages", sa.Column("telegram_message_id", sa.BigInteger()))
    op.add_column("lead_messages", sa.Column("delivery_failed", sa.Boolean()))
    op.create_index(
        "ix_lead_messages_telegram_message_id", "lead_messages", ["telegram_message_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_lead_messages_telegram_message_id", table_name="lead_messages")
    op.drop_column("lead_messages", "delivery_failed")
    op.drop_column("lead_messages", "telegram_message_id")
