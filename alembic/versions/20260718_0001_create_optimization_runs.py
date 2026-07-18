"""Create durable optimization run storage.

Revision ID: 20260718_0001
Revises:
Create Date: 2026-07-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260718_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "optimization_runs",
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=1024), nullable=True),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("result_payload", sa.JSON(), nullable=True),
        sa.Column("error_payload", sa.JSON(), nullable=True),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.String(length=255), nullable=True),
        sa.Column("approval_note", sa.Text(), nullable=True),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_optimization_runs_tenant_idempotency_key",
        ),
    )
    op.create_index(
        "ix_optimization_runs_request_id", "optimization_runs", ["request_id"], unique=False
    )
    op.create_index(
        "ix_optimization_runs_tenant_id", "optimization_runs", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_optimization_runs_status_created",
        "optimization_runs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_optimization_runs_tenant_created",
        "optimization_runs",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "agent_memory",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("namespace", sa.String(length=768), nullable=False),
        sa.Column("key", sa.String(length=512), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata_payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("namespace", "key", name="uq_agent_memory_namespace_key"),
    )
    op.create_index(
        "ix_agent_memory_namespace_created",
        "agent_memory",
        ["namespace", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_agent_memory_namespace_created", table_name="agent_memory")
    op.drop_table("agent_memory")
    op.drop_index("ix_optimization_runs_tenant_created", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_status_created", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_tenant_id", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_request_id", table_name="optimization_runs")
    op.drop_table("optimization_runs")
