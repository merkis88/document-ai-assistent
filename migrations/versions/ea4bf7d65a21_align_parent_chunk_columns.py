"""Align parent chunk columns with ORM."""

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "ea4bf7d65a21"
down_revision = "c7a6192f5e84"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document_chunks",
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0")
    )

    op.alter_column("document_chunks", "token_count", server_default=None)

    for name in ("pages", "section_path"):
        op.add_column(
            "document_chunks",
            sa.Column(name, JSONB(), nullable=False, server_default="[]")
        )

        op.alter_column("document_chunks", name, server_default=None)

    op.execute(
        """
        UPDATE document_chunks
        SET pages = jsonb_build_array(page_number)
        WHERE page_number IS NOT NULL
        """
    )

    for name in ("start_char", "end_char"):
        op.alter_column("document_chunks", name, nullable=True)


def downgrade() -> None:
    for name in ("start_char", "end_char"):
        op.alter_column("document_chunks", name, nullable=False)

    for name in ("section_path", "pages", "token_count"):
        op.drop_column("document_chunks", name)
