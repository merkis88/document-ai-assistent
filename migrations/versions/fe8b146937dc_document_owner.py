"""Add document ownership and optional Telegram account binding."""

import sqlalchemy as sa
from alembic import op

revision = "fe8b146937dc"
down_revision = "ea4bf7d65a21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("telegram_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_users_telegram_id", "users", ["telegram_id"], unique=True)

    # Existing documents stay private until ownership is verified.
    op.add_column("documents", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_documents_user_id", "documents", "users", ["user_id"], ["id"]
    )
    op.create_index("ix_documents_user_id", "documents", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_documents_user_id", table_name="documents")
    op.drop_constraint("fk_documents_user_id", "documents", type_="foreignkey")
    op.drop_column("documents", "user_id")
    op.drop_index("ix_users_telegram_id", table_name="users")
    op.drop_column("users", "telegram_id")
