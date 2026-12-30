"""Add role_brain_packs table for editable specialist instructions, examples, and lessons.

Revision ID: 0002_role_brain_packs
Revises: 0001_initial
Create Date: 2026-12-31
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_role_brain_packs"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "role_brain_packs" not in inspector.get_table_names():
        op.create_table(
            "role_brain_packs",
            sa.Column("role", sa.String(length=40), primary_key=True),
            sa.Column("custom_instructions", sa.Text(), nullable=False, server_default=""),
            sa.Column("examples_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("lessons_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "role_brain_packs" in inspector.get_table_names():
        op.drop_table("role_brain_packs")
