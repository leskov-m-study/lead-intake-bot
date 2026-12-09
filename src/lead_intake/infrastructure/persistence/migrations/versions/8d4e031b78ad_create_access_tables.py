"""Create users, roles and permissions.

Revision ID: 8d4e031b78ad
Revises: 52dc6f284bf3
"""

import sqlalchemy as sa
from alembic import op

revision = "8d4e031b78ad"
down_revision = "52dc6f284bf3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column(
            "telegram_user_id", sa.BigInteger(), primary_key=True, autoincrement=False
        ),
        sa.Column("username", sa.Text()),
        sa.CheckConstraint(
            "telegram_user_id > 0", name="ck_users_positive_telegram_id"
        ),
    )
    roles = op.create_table("roles", sa.Column("name", sa.Text(), primary_key=True))
    permissions = op.create_table(
        "permissions", sa.Column("name", sa.Text(), primary_key=True)
    )
    op.create_table(
        "user_roles",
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
    op.create_index(
        "uq_user_roles_single_admin",
        "user_roles",
        ["role_name"],
        unique=True,
        postgresql_where=sa.text("role_name = 'admin'"),
    )
    role_permissions = op.create_table(
        "role_permissions",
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
    matrix = {
        "admin": (
            "leads:read",
            "leads:read:own",
            "leads:edit",
            "metrics:read",
            "users:manage",
        ),
        "manager": ("leads:read", "leads:edit"),
        "guest": ("leads:read:own",),
    }
    op.bulk_insert(roles, [{"name": role} for role in matrix])
    op.bulk_insert(
        permissions, [{"name": permission} for permission in matrix["admin"]]
    )
    op.bulk_insert(
        role_permissions,
        [
            {"role_name": role, "permission_name": permission}
            for role, grants in matrix.items()
            for permission in grants
        ],
    )


def downgrade() -> None:
    op.drop_table("role_permissions")
    op.drop_table("user_roles")
    op.drop_table("permissions")
    op.drop_table("roles")
    op.drop_table("users")
