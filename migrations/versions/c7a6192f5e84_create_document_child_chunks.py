"""Create document child chunks.

Revision ID: c7a6192f5e84
Revises: 1084266429b6
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision = "c7a6192f5e84"
down_revision = "1084266429b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "document_child_chunks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("parent_chunk_id", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", VECTOR(1536), nullable=True),
        sa.ForeignKeyConstraint(
            ["parent_chunk_id"], ["document_chunks.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "parent_chunk_id", "chunk_index", name="uq_child_chunks_parent_index"
        ),
    )
    op.create_index(
        op.f("ix_document_child_chunks_parent_chunk_id"),
        "document_child_chunks",
        ["parent_chunk_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_document_child_chunks_parent_chunk_id"),
        table_name="document_child_chunks",
    )
    op.drop_table("document_child_chunks")