"""Add owner_id columns for per-browser chat, research, and media isolation.

Revision ID: 0003_owner_isolation
Revises: 0002_role_brain_packs
Create Date: 2026-12-31
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003_owner_isolation"
down_revision = "0002_role_brain_packs"
branch_labels = None
depends_on = None

_TABLES = ("conversations", "research_runs", "media_jobs")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    for table in _TABLES:
        if table not in existing_tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(table)}
        if "owner_id" not in cols:
            op.add_column(
                table,
                sa.Column("owner_id", sa.String(length=64), nullable=False, server_default="local"),
            )
        indexes = {ix["name"] for ix in inspector.get_indexes(table)}
        ix_name = f"ix_{table}_owner_id"
        if ix_name not in indexes:
            op.create_index(ix_name, table, ["owner_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    for table in _TABLES:
        if table not in existing_tables:
            continue
        indexes = {ix["name"] for ix in inspector.get_indexes(table)}
        ix_name = f"ix_{table}_owner_id"
        if ix_name in indexes:
            op.drop_index(ix_name, table_name=table)
        cols = {c["name"] for c in inspector.get_columns(table)}
        if "owner_id" in cols:
            op.drop_column(table, "owner_id")
