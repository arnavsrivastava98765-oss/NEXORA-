"""Add memory, benchmarks, vision attachments, work traces, and optional user BYOK tables.

Revision ID: 0004_ten_upgrades
Revises: 0003_owner_isolation
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0004_ten_upgrades"
down_revision = "0003_owner_isolation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("messages") as batch_op:
        batch_op.add_column(sa.Column("work_trace_json", sa.Text(), nullable=True))

    with op.batch_alter_table("attachments") as batch_op:
        batch_op.add_column(sa.Column("image_data_b64", sa.Text(), nullable=True))

    op.create_table(
        "memory_items",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("owner_id", sa.String(64), nullable=False, server_default="local"),
        sa.Column("category", sa.String(40), nullable=False, server_default="fact"),
        sa.Column("source", sa.String(40), nullable=False, server_default="user"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("embedding_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_memory_items_owner_id", "memory_items", ["owner_id"])

    op.create_table(
        "model_benchmarks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("score_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("passed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tasks", sa.Integer(), nullable=False, server_default="4"),
        sa.Column("avg_latency_ms", sa.Float(), nullable=True),
        sa.Column("avg_ttft_ms", sa.Float(), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("provider", "model", name="uq_bench_provider_model"),
    )

    op.create_table(
        "user_accounts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False, server_default="User"),
        sa.Column("password_hash", sa.String(256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_accounts_email", "user_accounts", ["email"], unique=True)

    op.create_table(
        "user_secrets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), sa.ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slot", sa.String(40), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "slot", name="uq_user_secret_slot"),
    )
    op.create_index("ix_user_secrets_user_id", "user_secrets", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_secrets_user_id", table_name="user_secrets")
    op.drop_table("user_secrets")
    op.drop_index("ix_user_accounts_email", table_name="user_accounts")
    op.drop_table("user_accounts")
    op.drop_table("model_benchmarks")
    op.drop_index("ix_memory_items_owner_id", table_name="memory_items")
    op.drop_table("memory_items")
    with op.batch_alter_table("attachments") as batch_op:
        batch_op.drop_column("image_data_b64")
    with op.batch_alter_table("messages") as batch_op:
        batch_op.drop_column("work_trace_json")
