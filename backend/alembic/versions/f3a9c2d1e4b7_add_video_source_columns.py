"""Add video source columns to documents, document_chunks, and message_sources

Revision ID: f3a9c2d1e4b7
Revises: e7c2f1a94b8d
Create Date: 2026-12-20 21:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a9c2d1e4b7"
down_revision: Union[str, None] = "e7c2f1a94b8d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # documents
    op.add_column(
        "documents",
        sa.Column(
            "source_type",
            sa.String(length=30),
            nullable=False,
            server_default="file",
        ),
    )
    op.add_column("documents", sa.Column("source_url", sa.Text(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("external_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("extraction_method", sa.String(length=40), nullable=True),
    )
    op.create_index(
        op.f("ix_documents_external_id"),
        "documents",
        ["external_id"],
        unique=False,
    )
    op.create_index(
        "ix_documents_chat_external_id",
        "documents",
        ["chat_id", "external_id"],
        unique=False,
    )
    op.create_index(
        "uq_documents_active_video",
        "documents",
        ["chat_id", "external_id"],
        unique=True,
        postgresql_where=sa.text(
            "external_id IS NOT NULL AND status IN ('UPLOADING', 'PROCESSING', 'READY')"
        ),
    )

    # document_chunks
    op.add_column(
        "document_chunks",
        sa.Column("start_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "document_chunks",
        sa.Column("end_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "document_chunks",
        sa.Column("locator", sa.String(length=64), nullable=True),
    )

    # message_sources
    op.add_column(
        "message_sources",
        sa.Column("start_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "message_sources",
        sa.Column("end_seconds", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("message_sources", "end_seconds")
    op.drop_column("message_sources", "start_seconds")

    op.drop_column("document_chunks", "locator")
    op.drop_column("document_chunks", "end_seconds")
    op.drop_column("document_chunks", "start_seconds")

    op.drop_index("uq_documents_active_video", table_name="documents")
    op.drop_index("ix_documents_chat_external_id", table_name="documents")
    op.drop_index(op.f("ix_documents_external_id"), table_name="documents")
    op.drop_column("documents", "extraction_method")
    op.drop_column("documents", "duration_seconds")
    op.drop_column("documents", "external_id")
    op.drop_column("documents", "source_url")
    op.drop_column("documents", "source_type")
