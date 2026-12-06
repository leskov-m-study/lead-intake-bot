"""Create the leads table and adopt the equivalent existing schema."""

import sqlalchemy as sa
from alembic import context, op

revision = "0001_create_leads"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = (
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text()),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("message_kind", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("voice_file_id", sa.Text()),
        sa.Column("transcription", sa.Text()),
    )
    op.create_table("leads", *columns, if_not_exists=True)

    if not context.is_offline_mode():
        bind = op.get_bind()
        inspector = sa.inspect(bind)
        actual = {
            column["name"]: (column["type"].compile(bind.dialect), column["nullable"])
            for column in inspector.get_columns("leads")
        }
        expected = {
            column.name: (column.type.compile(bind.dialect), column.nullable)
            for column in columns
        }
        primary_key = inspector.get_pk_constraint("leads")["constrained_columns"]
        if actual != expected or primary_key != ["id"]:
            raise RuntimeError("Existing leads table differs from the initial schema")


def downgrade() -> None:
    op.drop_table("leads")
