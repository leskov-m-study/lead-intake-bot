import sqlalchemy as sa

metadata = sa.MetaData()

leads = sa.Table(
    "leads",
    metadata,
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
