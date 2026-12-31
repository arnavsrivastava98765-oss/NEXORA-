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
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "messages" in existing_tables:
        msg_cols = {c["name"] for c in inspector.get_columns("messages")}
        if "work_trace_json" not in msg_cols:
            with op.batch_alter_table("messages") as batch_op:
                batch_op.add_column(sa.Column("work_trace_json", sa.Text(), nullable=True))

    if "attachments" in existing_tables:
        att_cols = {c["name"] for c in inspector.get_columns("attachments")}
        if "image_data_b64" not in att_cols:
            with op.batch_alter_table("attachments") as batch_op:
                batch_op.add_column(sa.Column("image_data_b64", sa.Text(), nullable=True))

    if "memory_items" not in existing_tables:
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
    else:
        ix = {i["name"] for i in inspector.get_indexes("memory_items")}
        if "ix_memory_items_owner_id" not in ix:
            op.create_index("ix_memory_items_owner_id", "memory_items", ["owner_id"])

    if "model_benchmarks" not in existing_tables:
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

    if "user_accounts" not in existing_tables:
        op.create_table(
            "user_accounts",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("display_name", sa.String(120), nullable=False, server_default="User"),
            sa.Column("password_hash", sa.String(256), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_user_accounts_email", "user_accounts", ["email"], unique=True)

    if "user_secrets" not in existing_tables:
        op.create_table(
            "user_secrets",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(32),
                sa.ForeignKey("user_accounts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("slot", sa.String(40), nullable=False),
            sa.Column("ciphertext", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("user_id", "slot", name="uq_user_secret_slot"),
        )
        op.create_index("ix_user_secrets_user_id", "user_secrets", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "user_secrets" in existing_tables:
        ix = {i["name"] for i in inspector.get_indexes("user_secrets")}
        if "ix_user_secrets_user_id" in ix:
            op.drop_index("ix_user_secrets_user_id", table_name="user_secrets")
        op.drop_table("user_secrets")

    if "user_accounts" in existing_tables:
        ix = {i["name"] for i in inspector.get_indexes("user_accounts")}
        if "ix_user_accounts_email" in ix:
            op.drop_index("ix_user_accounts_email", table_name="user_accounts")
        op.drop_table("user_accounts")

    if "model_benchmarks" in existing_tables:
        op.drop_table("model_benchmarks")

    if "memory_items" in existing_tables:
        ix = {i["name"] for i in inspector.get_indexes("memory_items")}
        if "ix_memory_items_owner_id" in ix:
            op.drop_index("ix_memory_items_owner_id", table_name="memory_items")
        op.drop_table("memory_items")

    if "attachments" in existing_tables:
        att_cols = {c["name"] for c in inspector.get_columns("attachments")}
        if "image_data_b64" in att_cols:
            with op.batch_alter_table("attachments") as batch_op:
                batch_op.drop_column("image_data_b64")

    if "messages" in existing_tables:
        msg_cols = {c["name"] for c in inspector.get_columns("messages")}
        if "work_trace_json" in msg_cols:
            with op.batch_alter_table("messages") as batch_op:
                batch_op.drop_column("work_trace_json")
