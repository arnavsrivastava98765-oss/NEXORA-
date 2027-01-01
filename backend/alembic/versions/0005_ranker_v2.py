"""Add Ranker v2 health/cooldown fields, provider_health circuit breaker, and benchmark infra columns.

Revision ID: 0005_ranker_v2
Revises: 0004_ten_upgrades
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0005_ranker_v2"
down_revision = "0004_ten_upgrades"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "model_metrics" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("model_metrics")}
        with op.batch_alter_table("model_metrics") as batch_op:
            if "health_state" not in cols:
                batch_op.add_column(sa.Column("health_state", sa.String(20), nullable=False, server_default="unverified"))
            if "consecutive_failures" not in cols:
                batch_op.add_column(sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"))
            if "cooldown_until" not in cols:
                batch_op.add_column(sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True))
            if "last_http_status" not in cols:
                batch_op.add_column(sa.Column("last_http_status", sa.Integer(), nullable=True))
            if "last_error_kind" not in cols:
                batch_op.add_column(sa.Column("last_error_kind", sa.String(40), nullable=True))
            if "ttft_ms_ewma" not in cols:
                batch_op.add_column(sa.Column("ttft_ms_ewma", sa.Float(), nullable=True))
            if "tps_ewma" not in cols:
                batch_op.add_column(sa.Column("tps_ewma", sa.Float(), nullable=True))
            if "success_ewma" not in cols:
                batch_op.add_column(sa.Column("success_ewma", sa.Float(), nullable=True))
            if "last_probed_at" not in cols:
                batch_op.add_column(sa.Column("last_probed_at", sa.DateTime(timezone=True), nullable=True))

    if "provider_health" not in existing_tables:
        op.create_table(
            "provider_health",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("provider", sa.String(40), nullable=False),
            sa.Column("tier", sa.String(20), nullable=False, server_default="default"),
            sa.Column("consecutive_quota_errors", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error_kind", sa.String(40), nullable=True),
            sa.Column("last_error_message", sa.String(240), nullable=True),
            sa.Column("env_fingerprint", sa.String(32), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("provider", "tier", name="uq_provider_health_tier"),
        )

    if "model_benchmarks" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("model_benchmarks")}
        with op.batch_alter_table("model_benchmarks") as batch_op:
            if "infra_error" not in cols:
                batch_op.add_column(sa.Column("infra_error", sa.Boolean(), nullable=False, server_default=sa.false()))
            if "error_kind" not in cols:
                batch_op.add_column(sa.Column("error_kind", sa.String(40), nullable=True))
            if "suite_version" not in cols:
                batch_op.add_column(sa.Column("suite_version", sa.Integer(), nullable=False, server_default="2"))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "model_benchmarks" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("model_benchmarks")}
        with op.batch_alter_table("model_benchmarks") as batch_op:
            for name in ("suite_version", "error_kind", "infra_error"):
                if name in cols:
                    batch_op.drop_column(name)

    if "provider_health" in existing_tables:
        op.drop_table("provider_health")

    if "model_metrics" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("model_metrics")}
        with op.batch_alter_table("model_metrics") as batch_op:
            for name in (
                "last_probed_at",
                "success_ewma",
                "tps_ewma",
                "ttft_ms_ewma",
                "last_error_kind",
                "last_http_status",
                "cooldown_until",
                "consecutive_failures",
                "health_state",
            ):
                if name in cols:
                    batch_op.drop_column(name)
