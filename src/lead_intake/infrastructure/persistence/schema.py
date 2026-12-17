import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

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
    sa.Column("description", sa.Text()),
    sa.Column("deadline", sa.Text()),
    sa.Column("budget", sa.Text()),
    sa.Column(
        "assignee_id",
        sa.BigInteger(),
        sa.ForeignKey(
            "users.telegram_user_id", ondelete="SET NULL", name="fk_leads_assignee"
        ),
    ),
)
sa.Index("ix_leads_assignee_id", leads.c.assignee_id)

lead_drafts = sa.Table(
    "lead_drafts",
    metadata,
    sa.Column("chat_id", sa.BigInteger(), primary_key=True),
    sa.Column("telegram_user_id", sa.BigInteger(), primary_key=True),
    sa.Column("payload", JSONB(), nullable=False),
)

lead_attachments = sa.Table(
    "lead_attachments",
    metadata,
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
        "(lead_id IS NULL AND draft_chat_id IS NOT NULL AND draft_user_id IS NOT NULL)"
        " OR (lead_id IS NOT NULL AND draft_chat_id IS NULL AND draft_user_id IS NULL)",
        name="ck_lead_attachment_owner",
    ),
    sa.CheckConstraint(
        "size = octet_length(content) AND size BETWEEN 1 AND 20000000",
        name="ck_lead_attachment_size",
    ),
)
sa.Index(
    "ix_lead_attachments_draft",
    lead_attachments.c.draft_chat_id,
    lead_attachments.c.draft_user_id,
    lead_attachments.c.position,
)
sa.Index(
    "ix_lead_attachments_lead", lead_attachments.c.lead_id, lead_attachments.c.position
)

lead_messages = sa.Table(
    "lead_messages",
    metadata,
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
    sa.Column("telegram_message_id", sa.BigInteger()),
    sa.Column("delivery_failed", sa.Boolean()),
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
sa.Index("ix_lead_messages_lead_id_id", lead_messages.c.lead_id, lead_messages.c.id)
sa.Index("ix_lead_messages_telegram_message_id", lead_messages.c.telegram_message_id)

users = sa.Table(
    "users",
    metadata,
    sa.Column(
        "telegram_user_id", sa.BigInteger(), primary_key=True, autoincrement=False
    ),
    sa.Column("username", sa.Text()),
    sa.Column("display_name", sa.Text()),
    sa.CheckConstraint("telegram_user_id > 0", name="ck_users_positive_telegram_id"),
)
roles = sa.Table("roles", metadata, sa.Column("name", sa.Text(), primary_key=True))
permissions = sa.Table(
    "permissions", metadata, sa.Column("name", sa.Text(), primary_key=True)
)
user_roles = sa.Table(
    "user_roles",
    metadata,
    sa.Column(
        "telegram_user_id",
        sa.BigInteger(),
        sa.ForeignKey("users.telegram_user_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "role_name",
        sa.Text(),
        sa.ForeignKey("roles.name", ondelete="CASCADE"),
        primary_key=True,
    ),
)
sa.Index(
    "uq_user_roles_single_admin",
    user_roles.c.role_name,
    unique=True,
    postgresql_where=user_roles.c.role_name == "admin",
)
role_permissions = sa.Table(
    "role_permissions",
    metadata,
    sa.Column(
        "role_name",
        sa.Text(),
        sa.ForeignKey("roles.name", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "permission_name",
        sa.Text(),
        sa.ForeignKey("permissions.name", ondelete="CASCADE"),
        primary_key=True,
    ),
)
