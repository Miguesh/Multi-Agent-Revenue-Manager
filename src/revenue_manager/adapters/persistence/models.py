"""Infrastructure-owned relational schema for durable workflow runs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    """Durable operational envelope plus serialized application contracts."""

    __tablename__ = "optimization_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_optimization_runs_tenant_idempotency_key",
        ),
        Index("ix_optimization_runs_status_created", "status", "created_at"),
        Index("ix_optimization_runs_tenant_created", "tenant_id", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request_payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    result_payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    error_payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)

    cancellation_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approval_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class MemoryRow(Base):
    """Tenant-scoped episodic agent memory stored behind ``MemoryPort``."""

    __tablename__ = "agent_memory"
    __table_args__ = (
        UniqueConstraint("namespace", "key", name="uq_agent_memory_namespace_key"),
        Index("ix_agent_memory_namespace_created", "namespace", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    namespace: Mapped[str] = mapped_column(String(768), nullable=False)
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
