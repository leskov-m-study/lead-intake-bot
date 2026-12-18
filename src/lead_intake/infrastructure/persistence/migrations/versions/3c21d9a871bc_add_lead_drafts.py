"""Store intake drafts and confirmed lead details.

Revision ID: 3c21d9a871bc
Revises: 8d4e031b78ad
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "3c21d9a871bc"
down_revision = "8d4e031b78ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("description", "deadline", "budget"):
        op.add_column("leads", sa.Column(name, sa.Text()))
    op.create_table(
        "lead_drafts",
        sa.Column("chat_id", sa.BigInteger(), primary_key=True),
        sa.Column("telegram_user_id", sa.BigInteger(), primary_key=True),
        sa.Column("payload", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("lead_drafts")
    for name in ("budget", "deadline", "description"):
        op.drop_column("leads", name)
