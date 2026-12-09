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

users = sa.Table(
    "users",
    metadata,
    sa.Column(
        "telegram_user_id", sa.BigInteger(), primary_key=True, autoincrement=False
    ),
    sa.Column("username", sa.Text()),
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
